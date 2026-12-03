"""Tools > Check Dependency Updates: newer versions for gradle/libs.versions.toml, plain "group:name:version"
strings in build files and the Gradle wrapper, looked up on Google's Maven, Maven Central and the Gradle
Plugin Portal. Edits keep the files' formatting, encoding and line endings."""

import json
import os
import re
import threading
import tkinter as tk
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import customtkinter as ctk

from . import __version__
from .config import (BG_COLOR, BUTTON_HOVER, ERROR_TEXT, ON_ACCENT, PRIMARY_COLOR, PRIMARY_HOVER, SCROLL_THUMB,
                     SCROLL_THUMB_HOVER, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from .util import FileLoadError, norm_path, read_text_file, write_text_file


def repo_urls():
    """Where versions are looked up (environment variables override them, the tests use a local server)."""
    env = os.environ.get
    return {
        "google": env("STUDIO_LITE_GOOGLE_MAVEN", "https://dl.google.com/android/maven2").rstrip("/"),
        "central": env("STUDIO_LITE_MAVEN_CENTRAL", "https://repo.maven.apache.org/maven2").rstrip("/"),
        "portal": env("STUDIO_LITE_PLUGIN_PORTAL", "https://plugins.gradle.org/m2").rstrip("/"),
        "gradle": env("STUDIO_LITE_GRADLE_VERSIONS", "https://services.gradle.org/versions/current"),
    }


GOOGLE_GROUPS = ("androidx.", "com.android.", "com.google.android.", "com.google.firebase", "com.google.gms",
                 "com.google.testing.platform", "com.google.mlkit", "com.google.ar")
PRERELEASE = {"alpha", "a", "beta", "b", "rc", "cr", "m", "milestone", "dev", "eap", "preview", "snapshot", "pre",
              "ea"}
STAGE_RANK = {"snapshot": 0, "dev": 0, "eap": 1, "ea": 1, "pre": 1, "preview": 1, "m": 1, "milestone": 1,
              "alpha": 2, "a": 2, "beta": 3, "b": 3, "rc": 4, "cr": 4}
TIMEOUT = 10


# ----------------------------------------------------------------------------- versions
def version_key(v):
    """Sortable key: 1.10.0 > 1.9.2, 2.0.0 > 2.0.0-rc01 > 2.0.0-beta02."""
    m = re.match(r"\d+(?:\.\d+)*", v)
    nums = tuple(int(x) for x in m.group(0).split(".")) if m else ()
    nums += (0,) * (6 - len(nums))
    rest = v[m.end():] if m else v
    tokens = re.findall(r"[A-Za-z]+|\d+", rest.lower())
    stage, stage_num = 9, 0
    for i, tok in enumerate(tokens):
        if tok in STAGE_RANK:
            stage = STAGE_RANK[tok]
            nxt = tokens[i + 1] if i + 1 < len(tokens) else "0"
            stage_num = int(nxt) if nxt.isdigit() else 0
            break
    return nums, stage, stage_num


def is_stable(v):
    return not any(tok in PRERELEASE for tok in re.findall(r"[a-z]+", v.lower()))


def flavor(v):
    """'33.3.1-android' -> 'android' (Guava style variants must stay the same variant)."""
    return "-".join(t for t in re.findall(r"[a-z]+", v.lower()) if t not in PRERELEASE)


def newest(versions, current):
    """The newest version worth offering: stable only, unless the project already uses a pre-release."""
    allow_pre = not is_stable(current)
    want = flavor(current)
    best = None
    for v in versions:
        if (not is_stable(v) and not allow_pre) or flavor(v) != want:
            continue
        if best is None or version_key(v) > version_key(best):
            best = v
    return best


def is_major_jump(current, latest):
    a, b = version_key(current)[0], version_key(latest)[0]
    return b[0] != a[0]


# ----------------------------------------------------------------------------- network
def fetch(url):
    """Body as text, or None for 'not there'. Raises OSError for network trouble."""
    req = urllib.request.Request(url, headers={"User-Agent": "StudioLite/%s" % __version__})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (403, 404, 410):
            return None
        raise OSError("HTTP %d from %s" % (e.code, url))
    except urllib.error.URLError as e:
        raise OSError("%s (%s)" % (e.reason, url))


def maven_versions(base, group, name):
    text = fetch("%s/%s/%s/maven-metadata.xml" % (base, group.replace(".", "/"), name))
    if not text:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    return [e.text.strip() for e in root.iter("version") if e.text and e.text.strip()]


def lookup(kind, coord, repos):
    """(versions, repository name) for a library 'group:name' or a plugin id."""
    if kind == "plugin":
        group, name = coord, coord + ".gradle.plugin"
        order = ["google", "portal"] if coord.startswith("com.android.") else ["portal", "central", "google"]
    else:
        group, name = coord.split(":", 1)
        order = ["google", "central"] if group.startswith(GOOGLE_GROUPS) else ["central", "google"]
    errors = []
    for repo in order:
        try:
            versions = maven_versions(repos[repo], group, name)
        except OSError as e:
            errors.append(str(e))
            continue
        if versions:
            return versions, repo
    if errors and len(errors) == len(order):
        raise OSError(errors[0])
    return None, None


# ----------------------------------------------------------------------------- project scanning
TOML_ENTRY_RE = re.compile(r'^\s*([A-Za-z0-9_.\-]+)\s*=\s*(.+?)\s*$')
STRING_RE = re.compile(r'^"([^"]*)"$')
FIELD_RE = re.compile(r'([A-Za-z.]+)\s*=\s*(?:"([^"]*)"|\{\s*ref\s*=\s*"([^"]*)"\s*\})')
COORD_RE = re.compile(r'''(["'])([A-Za-z0-9_.\-]+):([A-Za-z0-9_.\-]+):([0-9][A-Za-z0-9_.\-+]*)\1''')
GRADLE_DIST_RE = re.compile(r"gradle-(\d[\w.\-]*?)-(bin|all)\.zip")


def parse_catalog(text):
    """Version catalog -> (versions {key: (value, line index)}, users [(kind, coord, alias, version or None,
    ref key or None, line index)])."""
    versions, users, section = {}, [], None
    for i, raw in enumerate(text.split("\n")):
        line = raw.split("#", 1)[0] if raw.count('"') % 2 == 0 else raw
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip()
            continue
        m = TOML_ENTRY_RE.match(line)
        if not m or section not in ("versions", "libraries", "plugins"):
            continue
        key, value = m.group(1), m.group(2)
        if section == "versions":
            sm = STRING_RE.match(value)
            if sm:
                versions[key] = (sm.group(1), i)
            continue
        sm = STRING_RE.match(value)
        if sm:            # "group:name:version" / "plugin.id:version"
            parts = sm.group(1).split(":")
            if section == "libraries" and len(parts) == 3:
                users.append(("library", parts[0] + ":" + parts[1], key, parts[2], None, i))
            elif section == "plugins" and len(parts) == 2:
                users.append(("plugin", parts[0], key, parts[1], None, i))
            continue
        fields = {}
        for f in FIELD_RE.finditer(value):
            name, val, ref = f.group(1), f.group(2), f.group(3)
            if name == "version" and ref is not None:
                fields["version.ref"] = ref
            elif val is not None:
                fields[name] = val
        if section == "libraries":
            coord = fields.get("module") or (fields.get("group") and fields.get("name")
                                             and fields["group"] + ":" + fields["name"])
            kind = "library"
        else:
            coord, kind = fields.get("id"), "plugin"
        if not coord or ("version" not in fields and "version.ref" not in fields):
            continue          # e.g. Compose libraries whose version comes from the BOM
        users.append((kind, coord, key, fields.get("version"), fields.get("version.ref"), i))
    return versions, users


def build_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("build", ".gradle", ".git", ".idea", "node_modules")
                       and not d.startswith(".")]
        if os.path.relpath(dirpath, root).count(os.sep) > 3:
            dirnames[:] = []
        for f in filenames:
            if f.endswith((".gradle", ".gradle.kts")):
                found.append(os.path.join(dirpath, f))
    return sorted(found)


def scan_project(root):
    """Everything with a version in the project: a list of 'items' to look up."""
    items = {}        # (file, where) -> item

    def item_for(path, where, current, label):
        k = (path, where)
        if k not in items:
            items[k] = {"file": path, "where": where, "current": current, "label": label, "artifacts": []}
        return items[k]
    catalog = os.path.join(root, "gradle", "libs.versions.toml")
    if os.path.isfile(catalog):
        text = read_text_file(catalog)[0]
        versions, users = parse_catalog(text)
        for kind, coord, alias, version, ref, line in users:
            if ref is not None:
                if ref in versions:
                    item = item_for(catalog, ("versions", ref), versions[ref][0], ref)
                    item["artifacts"].append((kind, coord, alias))
            elif version:
                item = item_for(catalog, ("line", line, version), version, alias)
                item["artifacts"].append((kind, coord, alias))
    for path in build_files(root):
        try:
            text = read_text_file(path)[0]
        except (OSError, FileLoadError):
            continue
        for m in COORD_RE.finditer(text):
            group, name, version = m.group(2), m.group(3), m.group(4)
            coord = group + ":" + name
            item = item_for(path, ("coord", coord, version), version, coord)
            item["artifacts"].append(("library", coord, coord))
    wrapper = os.path.join(root, "gradle", "wrapper", "gradle-wrapper.properties")
    if os.path.isfile(wrapper):
        m = GRADLE_DIST_RE.search(read_text_file(wrapper)[0])
        if m:
            item = item_for(wrapper, ("gradle",), m.group(1), "Gradle")
            item["artifacts"].append(("gradle", "gradle", "Gradle wrapper"))
    return list(items.values())


def check_updates(root, progress=None):
    """Look every item up. Returns (updates, up_to_date, problems)."""
    repos = repo_urls()
    items = scan_project(root)
    cache, lock = {}, threading.Lock()

    def find(kind, coord):
        with lock:
            if (kind, coord) in cache:
                return cache[(kind, coord)]
        if kind == "gradle":
            body = fetch(repos["gradle"])
            data = json.loads(body) if body else {}
            result = ([data["version"]], "gradle") if data.get("version") else (None, None)
        else:
            result = lookup(kind, coord, repos)
        with lock:
            cache[(kind, coord)] = result
        return result

    def check(item):
        latest_each, repo, problem = [], None, None
        for kind, coord, alias in item["artifacts"]:
            try:
                versions, repo = find(kind, coord)
            except (OSError, ValueError) as e:
                problem = "could not check: %s" % e
                continue
            if not versions:
                problem = "%s not found on Google Maven, Maven Central or the Gradle Plugin Portal" % coord
                continue
            best = newest(versions, item["current"])
            if best:
                latest_each.append(best)
        if progress:
            progress()
        if not latest_each:
            return dict(item, problem=problem or "no versions found")
        # artifacts sharing one version (e.g. Kotlin plugins) can only move as far as the slowest one
        latest = min(latest_each, key=version_key)
        return dict(item, latest=latest, repo=repo, problem=None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(check, items))
    updates, current, problems = [], [], []
    for r in results:
        if r.get("problem"):
            problems.append(r)
        elif version_key(r["latest"]) > version_key(r["current"]):
            r["major"] = is_major_jump(r["current"], r["latest"])
            updates.append(r)
        else:
            current.append(r)
    updates.sort(key=lambda r: (os.path.basename(r["file"]) != "libs.versions.toml", r["label"].lower()))
    return updates, current, problems


def apply_updates(updates, buffers=None):
    """Write the new versions. buffers: {norm path: text} for files open in the editor.
    Returns ({path: new text}, [problems])."""
    by_file, problems = {}, []
    for u in updates:
        by_file.setdefault(u["file"], []).append(u)
    out = {}
    for path, ups in by_file.items():
        key = norm_path(path)
        try:
            if buffers and key in buffers:
                text = buffers[key]
            else:
                text = read_text_file(path)[0]
        except (OSError, FileLoadError) as e:
            problems.append("%s: %s" % (path, e))
            continue
        lines = text.split("\n")
        for u in ups:
            where = u["where"]
            if where[0] == "versions":
                rx = re.compile(r'^(\s*%s\s*=\s*")%s(")' % (re.escape(where[1]), re.escape(u["current"])))
                section, done = None, False
                for i, line in enumerate(lines):
                    s = line.strip()
                    if s.startswith("[") and s.endswith("]"):
                        section = s[1:-1].strip()
                    elif section == "versions" and rx.match(line):
                        lines[i] = rx.sub(lambda m: m.group(1) + u["latest"] + m.group(2), line, count=1)
                        done = True
                        break
            elif where[0] == "line":
                i = where[1]
                old = '"%s"' % where[2]
                old_coord = ':%s"' % where[2]
                done = i < len(lines) and (old in lines[i] or old_coord in lines[i])
                if done:
                    if old_coord in lines[i]:
                        lines[i] = lines[i].replace(old_coord, ':%s"' % u["latest"], 1)
                    else:
                        lines[i] = lines[i].replace(old, '"%s"' % u["latest"], 1)
            elif where[0] == "coord":
                pattern = re.compile(r'''(["'])%s:%s\1''' % (re.escape(where[1]), re.escape(where[2])))
                joined = "\n".join(lines)
                new, n = pattern.subn(lambda m: m.group(1) + where[1] + ":" + u["latest"] + m.group(1), joined)
                done = n > 0
                lines = new.split("\n")
            else:   # gradle wrapper
                joined = "\n".join(lines)
                new, n = re.subn(r"gradle-%s-(bin|all)\.zip" % re.escape(u["current"]),
                                 lambda m: "gradle-%s-%s.zip" % (u["latest"], m.group(1)), joined)
                done = n > 0
                lines = new.split("\n")
            if not done:
                problems.append("%s: %s %s not found (file changed?)" % (os.path.basename(path), u["label"],
                                                                          u["current"]))
        out[path] = "\n".join(lines)
    return out, problems


# ----------------------------------------------------------------------------- UI
class DepsMixin:
    def check_dependency_updates(self):
        if not self.require_project():
            return
        root = self.project_path
        self.notify("Checking for dependency updates...")
        self.deps_result = None

        def work():
            try:
                result = check_updates(root)
            except (OSError, FileLoadError, ValueError) as e:
                self.call_ui(self.notify, "Dependency check failed: %s" % e, "t_error")
                return
            self.call_ui(self._show_dependency_updates, root, *result)
        self._start_job("deps", work)

    def _show_dependency_updates(self, root, updates, current, problems):
        self.deps_result = (updates, current, problems)          # used by tests
        if root != self.project_path:
            return
        for p in problems:
            self.log("Dependency check: %s %s - %s" % (p["label"], p["current"], p["problem"]), "t_warn")
        if not updates:
            msg = "All %d dependencies are up to date." % len(current)
            if problems:
                msg += " %d could not be checked (see Build window)." % len(problems)
            self.notify(msg, "t_warn" if problems else "t_ok")
            return
        win = self._dialog("Dependency Updates", 640, 460)
        tk.Label(win, text="%d update%s available" % (len(updates), "" if len(updates) == 1 else "s"),
                 bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(12, "bold")).pack(anchor="w", padx=18, pady=(14, 0))
        tk.Label(win, text="Stable versions from Google Maven, Maven Central and the Gradle Plugin Portal. "
                           "Major updates (⚠) can need code changes, so they start unticked. "
                           "Commit first so you can go back.", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9),
                 justify="left", wraplength=self.px(600)).pack(anchor="w", padx=18, pady=(2, 8))
        buttons = ctk.CTkFrame(win, fg_color="transparent")
        buttons.pack(side="bottom", fill="x")
        listing = ctk.CTkScrollableFrame(win, fg_color=SURFACE_COLOR, corner_radius=6,
                                         scrollbar_button_color=SCROLL_THUMB,
                                         scrollbar_button_hover_color=SCROLL_THUMB_HOVER)
        listing.pack(fill="both", expand=True, padx=18)
        listing.grid_columnconfigure(1, weight=1)
        ticks = []
        for i, u in enumerate(updates):
            var = tk.BooleanVar(value=not u["major"])
            ctk.CTkCheckBox(listing, text="", variable=var, width=24, checkbox_width=18, checkbox_height=18,
                            onvalue=True, offvalue=False, command=lambda: refresh()).grid(row=i, column=0, padx=(8, 0),
                                                                                         pady=3)
            used_by = ", ".join(sorted({a[2] for a in u["artifacts"]}))
            name = u["label"] + ("" if used_by == u["label"] else "  (%s)" % used_by)
            ctk.CTkLabel(listing, text=name if len(name) < 60 else name[:57] + "...", anchor="w",
                         text_color=TEXT_PRIMARY, font=self.cf(11)).grid(row=i, column=1, sticky="w", padx=6)
            ctk.CTkLabel(listing, text="%s  →  %s%s" % (u["current"], u["latest"], "  ⚠" if u["major"] else ""),
                         anchor="e", text_color=ERROR_TEXT if u["major"] else TEXT_SECONDARY,
                         font=self.cf(11)).grid(row=i, column=2, sticky="e", padx=(6, 10))
            ticks.append((var, u))
        footer = []
        if current:
            footer.append("%d up to date" % len(current))
        if problems:
            footer.append("%d not checked (see Build window)" % len(problems))
        ctk.CTkLabel(buttons, text=", ".join(footer), text_color=TEXT_SECONDARY, font=self.cf(10)).pack(
            side="left", padx=18)
        apply_btn = ctk.CTkButton(buttons, text="Update", width=120, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                                  text_color=ON_ACCENT)
        apply_btn.pack(side="right", padx=(6, 18), pady=14)
        ctk.CTkButton(buttons, text="Close", width=80, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=win.destroy).pack(side="right", pady=14)

        def refresh():
            n = sum(1 for var, u in ticks if var.get())
            apply_btn.configure(text="Update %d" % n if n else "Update", state="normal" if n else "disabled")

        def apply():
            chosen = [u for var, u in ticks if var.get()]
            win.destroy()
            self.apply_dependency_updates(chosen)
        apply_btn.configure(command=apply)
        refresh()
        self._deps_ui = (win, ticks, apply)        # used by tests

    def apply_dependency_updates(self, chosen):
        modified = [t for t in self.tabs.values() if t.is_modified()
                    and any(norm_path(u["file"]) == norm_path(t.path) for u in chosen)]
        if modified:
            self.notify("Save %s first, it has unsaved changes." % os.path.basename(modified[0].path), "t_warn")
            return
        texts, problems = apply_updates(chosen)
        written = []
        for path, text in texts.items():
            try:
                _, enc, nl = read_text_file(path)
                write_text_file(path, text, enc, nl)
                written.append(path)
            except (OSError, FileLoadError, UnicodeEncodeError) as e:
                problems.append("%s: %s" % (path, e))
        for tab in self.tabs.values():
            if any(norm_path(p) == norm_path(tab.path) for p in written):
                tab.reload()
        for p in problems:
            self.log("Dependency update: %s" % p, "t_error")
        n = len(chosen) - len(problems)
        self.notify("Updated %d version%s. Make Project downloads them%s." % (
            n, "" if n == 1 else "s", "" if not problems else " (%d problem%s, see Build window)" % (
                len(problems), "" if len(problems) == 1 else "s")), "t_error" if problems else "t_ok",
            action=("Make Project", self.make_project))
        if hasattr(self, "refresh_git_soon"):
            self.refresh_git_soon()
