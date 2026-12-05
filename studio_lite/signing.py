"""Release signing: keystore.properties + .gitignore + signingConfigs in build.gradle(.kts),
build variants (debug / release / custom build types and flavors) and one-click signed AAB / APK."""

import os
import re
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .dialogs import ask_open_file
from .config import (BG_COLOR, ERROR_TEXT, PRIMARY_COLOR, PRIMARY_HOVER, SURFACE_COLOR, SURFACE_ELEVATED,
                     TEXT_PRIMARY, TEXT_SECONDARY)
from .util import FileLoadError, find_keytool, norm_path, read_text_file, run_capture, write_text_file

PROPS_FILE = "keystore.properties"
MARKER = "keystoreProperties"

KTS_LOADER = '''

val keystorePropertiesFile = rootProject.file("keystore.properties")
val keystoreProperties = Properties()
if (keystorePropertiesFile.exists()) {
    keystorePropertiesFile.inputStream().use { keystoreProperties.load(it) }
}
'''
GROOVY_LOADER = '''

def keystorePropertiesFile = rootProject.file('keystore.properties')
def keystoreProperties = new Properties()
if (keystorePropertiesFile.exists()) {
    keystorePropertiesFile.withInputStream { keystoreProperties.load(it) }
}
'''
KTS_SIGNING = '''
    signingConfigs {
        create("release") {
            if (keystorePropertiesFile.exists()) {
                storeFile = rootProject.file(keystoreProperties["storeFile"] as String)
                storePassword = keystoreProperties["storePassword"] as String
                keyAlias = keystoreProperties["keyAlias"] as String
                keyPassword = keystoreProperties["keyPassword"] as String
            }
        }
    }'''
GROOVY_SIGNING = '''
    signingConfigs {
        release {
            if (keystorePropertiesFile.exists()) {
                storeFile rootProject.file(keystoreProperties['storeFile'])
                storePassword keystoreProperties['storePassword']
                keyAlias keystoreProperties['keyAlias']
                keyPassword keystoreProperties['keyPassword']
            }
        }
    }'''
KTS_USE = '\n            signingConfig = signingConfigs.getByName("release")'
GROOVY_USE = "\n            signingConfig signingConfigs.release"


KTS_IMPORT = "import java.util.Properties"
DEFAULT_ALIAS = "key0"                 # Android Studio's default key alias


def add_kts_import(content):
    """Add `import java.util.Properties` to a build.gradle.kts. It goes after @file: annotations and other
    imports, before the first statement (Kotlin scripts only allow imports there). Writing
    java.util.Properties() inline doesn't work: with a `java` extension in the project (AGP 9, the java
    plugin...), `java` means that extension, not the package ("Unresolved reference 'util'")."""
    if re.search(r"^\s*import\s+java\.util\.Properties\s*$", content, re.M):
        return content
    pos, i = 0, 0
    lines = content.split("\n")
    in_comment = False
    for n, line in enumerate(lines):
        s = line.strip()
        if in_comment:
            in_comment = "*/" not in s
            continue
        if s.startswith("/*"):
            in_comment = "*/" not in s
            continue
        if not s or s.startswith("//") or s.startswith("@file:") or s.startswith("import "):
            if s.startswith(("@file:", "import ")):
                i = n + 1
            continue
        break
    pos = len("\n".join(lines[:i])) + (1 if i else 0)
    text = KTS_IMPORT + "\n" + ("" if i else "\n")
    return content[:pos] + text + content[pos:]


def keystore_aliases(listing):
    """Key aliases from `keytool -list` output (lines like 'key0, 5 Dec 2026, PrivateKeyEntry,')."""
    return [line.split(",", 1)[0].strip() for line in listing.splitlines()
            if "PrivateKeyEntry" in line and "," in line]


def repair_kts_signing(content):
    """Fix build files wired by Studio Lite 1.0 (java.util.Properties() inline). Returns the new content."""
    if MARKER not in content or "java.util.Properties()" not in content:
        return content
    return add_kts_import(content.replace("java.util.Properties()", "Properties()"))


class SigningError(Exception):
    pass


def mask_code(text):
    """Replace comments and string contents with spaces (same length) so braces can be counted safely."""
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r'//[^\n]*|/\*[\s\S]*?\*/|"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', blank, text)


def match_brace(masked, open_idx):
    depth = 0
    for i in range(open_idx, len(masked)):
        c = masked[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def find_block(masked, pattern, start=0, end=None, top_level=True):
    """(open_brace, close_brace) of the first `pattern {` inside masked[start:end]; with top_level only at
    nesting depth 0 relative to start."""
    end = len(masked) if end is None else end
    for m in re.finditer(pattern + r"\s*\{", masked[start:end]):
        pos = start + m.start()
        if top_level and masked[start:pos].count("{") != masked[start:pos].count("}"):
            continue
        open_idx = start + m.end() - 1
        close = match_brace(masked, open_idx)
        if close > 0:
            return open_idx, close
    return None


def wire_signing(content, kts):
    """Return build file content with release signing read from keystore.properties.
    Raises SigningError if the file already has its own signing setup (we don't touch that)."""
    if MARKER in content:
        return content
    masked = mask_code(content)
    android = find_block(masked, r"\bandroid")
    if not android:
        raise SigningError("No android { } block found.")
    a_open, a_close = android
    inner = (a_open + 1, a_close)
    if find_block(masked, r"\bsigningConfigs", *inner):
        raise SigningError("This build file already has its own signingConfigs block.")
    edits = []                                   # (position, text) - applied from the end
    plugins = find_block(masked, r"\bplugins")
    edits.append((plugins[1] + 1 if plugins else 0, KTS_LOADER if kts else GROOVY_LOADER))
    edits.append((a_open + 1, KTS_SIGNING if kts else GROOVY_SIGNING))
    use = KTS_USE if kts else GROOVY_USE
    build_types = find_block(masked, r"\bbuildTypes", *inner)
    if build_types:
        b_open, b_close = build_types
        release = (find_block(masked, r"\brelease", b_open + 1, b_close)
                   or find_block(masked, r"getByName\(\s*\"release\"\s*\)", b_open + 1, b_close))
        if release:
            if re.search(r"\bsigningConfig\b", masked[release[0]:release[1]]):
                raise SigningError("The release build type already sets a signingConfig.")
            edits.append((release[0] + 1, use))
        else:
            edits.append((b_open + 1, "\n        release {%s\n        }" % use))
    else:
        edits.append((a_close, "    buildTypes {\n        release {%s\n        }\n    }\n" % use))
    for pos, text in sorted(edits, key=lambda e: e[0], reverse=True):
        content = content[:pos] + text + content[pos:]
    return add_kts_import(content) if kts else content


def props_escape(value):
    """Escape a value for java.util.Properties (which reads files as ISO-8859-1)."""
    out = value.replace("\\", "\\\\")
    if out.startswith(" "):
        out = "\\" + out
    return "".join(c if 32 <= ord(c) < 127 else "\\u%04x" % ord(c) for c in out)


def write_keystore_properties(project, jks, alias, password):
    try:
        rel = os.path.relpath(jks, project)
    except ValueError:                           # different drive on Windows
        rel = jks
    store = (rel if not rel.startswith("..") else os.path.abspath(jks)).replace("\\", "/")
    text = ("# Release signing for Gradle - created by Studio Lite.\n"
            "# Keep this file private. It is listed in .gitignore - never commit it.\n"
            "storeFile=%s\nstorePassword=%s\nkeyAlias=%s\nkeyPassword=%s\n"
            % (props_escape(store), props_escape(password), props_escape(alias), props_escape(password)))
    path = os.path.join(project, PROPS_FILE)
    write_text_file(path, text, "utf-8", "\n")
    return path


def ensure_gitignore(project, entries=(PROPS_FILE, "*.jks", "*.keystore")):
    path = os.path.join(project, ".gitignore")
    try:
        text, enc, nl = read_text_file(path)
    except (OSError, FileLoadError):
        text, enc, nl = "", "utf-8", "\n"
    lines = [l.strip() for l in text.split("\n")]
    missing = [e for e in entries if e not in lines]
    if missing:
        if text and not text.endswith("\n"):
            text += "\n"
        text += "\n# Signing secrets (Studio Lite)\n" + "\n".join(missing) + "\n"
        write_text_file(path, text, enc, nl)
    return missing


def parse_variants(content):
    """Build variants from buildTypes (+ one flavor dimension), e.g. ['debug', 'release', 'freeDebug']."""
    masked = mask_code(content)
    android = find_block(masked, r"\bandroid")
    if not android:
        return ["debug", "release"]

    def names(block_pattern):
        blk = find_block(masked, block_pattern, android[0] + 1, android[1])
        if not blk:
            return []
        inner_start, inner_end = blk[0] + 1, blk[1]
        found = []
        rx = r"(?:create|getByName|maybeCreate|register)\(\s*\"(\w+)\"\s*\)\s*(?:\{|$)|\b([A-Za-z_]\w*)\s*\{"
        for m in re.finditer(rx, content[inner_start:inner_end], re.M):
            pos = inner_start + m.start()
            if masked[inner_start:pos].count("{") != masked[inner_start:pos].count("}"):
                continue
            n = m.group(1) or m.group(2)
            if n and n not in found and n not in ("getByName", "create", "named", "all", "configureEach"):
                found.append(n)
        return found
    types = names(r"\bbuildTypes")
    for default in ("release", "debug"):
        if default not in types:
            types.insert(0, default)
    types = ["debug", "release"] + [t for t in types if t not in ("debug", "release")]
    flavors = names(r"\bproductFlavors")
    dims = re.search(r"flavorDimensions[^\n]*", masked)
    if flavors and not (dims and dims.group(0).count(",") >= 1):
        return [f + t[0].upper() + t[1:] for f in flavors for t in types]
    return types


def build_type_of(variant, variants_types=("debug", "release")):
    low = variant.lower()
    for t in sorted(variants_types, key=len, reverse=True):
        if low.endswith(t.lower()):
            return t
    return variant


class SigningMixin:
    # ----- variants -----
    def reload_variants(self):
        variants = ["debug", "release"]
        if self.app_build_file:
            try:
                variants = parse_variants(read_text_file(self.app_build_file)[0]) or variants
            except (OSError, FileLoadError):
                pass
        self.variants = variants
        self.variant_menu.configure(values=variants)
        if self.variant_var.get() not in variants:
            self.variant_var.set("debug" if "debug" in variants else variants[0])
        self._variant = self.variant_var.get()
        self.settings["build_variant"] = self._variant

    def variant(self):
        """Selected build variant. A plain attribute, so worker threads may read it (Tk variables may not)."""
        return getattr(self, "_variant", None) or "debug"

    def variant_task(self, verb, variant=None):
        v = variant or self.variant()
        return self.mtask(verb + v[0].upper() + v[1:])

    def _on_variant_selected(self, value):
        self._variant = value
        self.settings["build_variant"] = value
        from .config import save_settings
        save_settings(self.settings)
        self.notify("Build variant: %s" % value)

    # ----- signing state -----
    def signing_ready(self):
        if not self.project_path or not self.app_build_file:
            return False
        if not os.path.isfile(os.path.join(self.project_path, PROPS_FILE)):
            return False
        try:
            return MARKER in read_text_file(self.app_build_file)[0]
        except (OSError, FileLoadError):
            return False

    def setup_signing(self, jks, alias, password):
        """Write keystore.properties, protect it with .gitignore and wire build.gradle. Returns True on success."""
        if not self.require_project() or not self.app_build_file:
            return False
        tab = self.tabs.get(norm_path(self.app_build_file))
        if tab and tab.is_modified():
            messagebox.showwarning("Unsaved changes", "Save or close %s first." % os.path.basename(self.app_build_file),
                                   parent=self)
            return False
        try:
            write_keystore_properties(self.project_path, jks, alias, password)
            added = ensure_gitignore(self.project_path)
        except OSError as e:
            self.log("Could not write keystore.properties: %s" % e, "t_error")
            return False
        try:
            content, enc, nl = read_text_file(self.app_build_file)
            new = wire_signing(content, self.app_build_file.endswith(".kts"))
        except SigningError as e:
            self.log("keystore.properties written, but %s Add the release signingConfig yourself "
                     "(see developer.android.com/studio/publish/app-signing)." % e, "t_warn")
            return False
        except (OSError, FileLoadError) as e:
            self.log("Could not read %s: %s" % (self.app_build_file, e), "t_error")
            return False
        if new != content:
            write_text_file(self.app_build_file, new, enc, nl)
            if tab:
                tab.reload()
        self.log("Release signing set up: keystore.properties%s + signingConfigs in %s." % (
            " (added to .gitignore)" if added else "", os.path.basename(self.app_build_file)), "t_ok")
        self.notify("Release signing ready - Tools > Build Signed App Bundle.", "t_ok")
        self.reload_variants()
        self.refresh_tree()
        return True

    def signing_dialog(self):
        """Tools > Set Up Release Signing: use an existing keystore."""
        if not self.require_project():
            return
        win = self._dialog("Set Up Release Signing", 480, 300)
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=18, pady=14)
        frame.grid_columnconfigure(1, weight=1)
        tk.Label(frame, text="Signs release builds with your keystore. Passwords go into keystore.properties,\n"
                             "which is added to .gitignore so it never ends up in git.", bg=BG_COLOR,
                 fg=TEXT_SECONDARY, font=self.uf(9), justify="left").grid(row=0, column=0, columnspan=3, sticky="w",
                                                                         pady=(0, 10))
        entries = {}
        default_jks = os.path.join(self.project_path, "release-key.jks")
        for row, (label, show, default) in enumerate((("Keystore (.jks)", "", default_jks if os.path.isfile(default_jks)
                                                        else ""), ("Key alias", "", DEFAULT_ALIAS),
                                                       ("Password", "*", "")), start=1):
            tk.Label(frame, text=label, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(
                row=row, column=0, sticky="w", pady=4)
            e = ctk.CTkEntry(frame, show=show, height=28, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                             border_color=SURFACE_ELEVATED)
            e.grid(row=row, column=1, sticky="ew", pady=4, padx=(10, 0))
            if default:
                e.insert(0, default)
            entries[label] = e

        def browse():
            p = ask_open_file(parent=win, initialdir=self.project_path,
                                           filetypes=[("Keystore", "*.jks *.keystore"), ("All files", "*")])
            if p:
                entries["Keystore (.jks)"].delete(0, "end")
                entries["Keystore (.jks)"].insert(0, p)
        ctk.CTkButton(frame, text="...", width=32, fg_color=SURFACE_ELEVATED, command=browse,
                      text_color=TEXT_PRIMARY).grid(
            row=1, column=2, padx=(4, 0))
        error = tk.Label(frame, text="", bg=BG_COLOR, fg=ERROR_TEXT, font=self.uf(9), wraplength=420, justify="left")
        error.grid(row=4, column=0, columnspan=3, sticky="w")

        def go():
            jks, alias, pwd = (entries["Keystore (.jks)"].get().strip(), entries["Key alias"].get().strip(),
                               entries["Password"].get())
            if not os.path.isfile(jks):
                error.configure(text="Choose your .jks keystore file (or create one: Tools > Generate Keystore).")
                return
            if not alias or not pwd:
                error.configure(text="Enter the key alias and password.")
                return
            keytool = find_keytool()
            if keytool:              # check the password/alias before writing anything
                env = dict(os.environ, SL_KEYSTORE_PASS=pwd)
                rc, out = run_capture([keytool, "-list", "-keystore", jks, "-alias", alias,
                                       "-storepass:env", "SL_KEYSTORE_PASS"], timeout=30, env=env)
                if rc != 0:
                    # the password may be right and only the alias wrong: see which aliases the keystore has
                    rc2, listing = run_capture([keytool, "-list", "-keystore", jks, "-storepass:env",
                                                "SL_KEYSTORE_PASS"], timeout=30, env=env)
                    aliases = keystore_aliases(listing) if rc2 == 0 else []
                    if len(aliases) == 1:
                        alias = aliases[0]                       # the only key in it: use that
                        entries["Key alias"].delete(0, "end")
                        entries["Key alias"].insert(0, alias)
                    elif aliases:
                        error.configure(text="No key '%s' in this keystore. Its keys: %s" % (alias, ", ".join(aliases)))
                        return
                    else:
                        error.configure(text="Keystore check failed: wrong password?\n" +
                                        (out.strip().splitlines() or [""])[-1][:160])
                        return
            if self.setup_signing(jks, alias, pwd):
                win.destroy()
        ctk.CTkButton(win, text="Set Up Signing", width=130, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=go).pack(side="right", padx=18, pady=(0, 14))
        self._signing_ui = (win, entries, go)          # used by tests

    def _repair_signing_wiring(self):
        path = self.app_build_file
        if not path or not path.endswith(".kts"):
            return
        try:
            content, enc, nl = read_text_file(path)
        except (OSError, FileLoadError):
            return
        fixed = repair_kts_signing(content)
        if fixed != content:
            tab = self.tabs.get(norm_path(path))
            if tab is not None and tab.is_modified():
                return
            write_text_file(path, fixed, enc, nl)
            if tab is not None:
                tab.reload()
            self.log("Fixed the signing code in %s (import java.util.Properties)." % os.path.basename(path), "t_ok")

    def build_signed(self, kind="bundle"):
        """One click: signed release AAB (kind='bundle') or APK (kind='apk')."""
        if not self.require_project():
            return
        self._repair_signing_wiring()
        if not self.signing_ready():
            if messagebox.askyesno("Release signing not set up",
                                   "Release builds need your keystore.\n\nSet up release signing now?", parent=self):
                self.signing_dialog()
            return
        release = "release"
        if self.variant() != "release" and build_type_of(self.variant()) == "release":
            release = self.variant()                  # e.g. freeRelease
        self.run_gradle([self.variant_task("bundle" if kind == "bundle" else "assemble", release)])
