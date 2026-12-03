"""File, process and tool helpers (no UI)."""

import os
import re
import shlex
import shutil
import signal
import subprocess
import urllib.parse

from .config import (APP_NAME, BINARY_EXTS, IS_MAC, IS_WIN, MAX_OPEN_BYTES, NO_WINDOW)
from .highlight import LOGCAT_RE


class FileLoadError(Exception):
    pass


UTF8_BOM = b"\xef\xbb\xbf"


def read_text_file(path):
    """Return (text, encoding, newline). Text always uses '\\n'.
    Raises FileLoadError for binary or huge files."""
    if os.path.splitext(path)[1].lower() in BINARY_EXTS:
        raise FileLoadError("binary file")
    size = os.path.getsize(path)
    if size > MAX_OPEN_BYTES:
        raise FileLoadError("file is %.1f MB (limit %d MB)" % (size / 1048576, MAX_OPEN_BYTES // 1048576))
    with open(path, "rb") as f:
        raw = f.read()
    if b"\x00" in raw[:8192]:
        raise FileLoadError("binary file")
    encoding = "utf-8-sig" if raw.startswith(UTF8_BOM) else "utf-8"
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = "latin-1"          # round-trips every byte, so saving can't corrupt it
        text = raw.decode(encoding)
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n").replace("\r", "\n"), encoding, newline


def write_text_file(path, text, encoding="utf-8", newline="\n"):
    """Write atomically (temp file + rename) keeping line endings, BOM and permissions."""
    target = os.path.realpath(path)
    data = text.replace("\n", newline).encode(encoding)
    tmp = target + ".sltmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            shutil.copymode(target, tmp)     # keeps gradlew executable on Linux
        except OSError:
            pass
        os.replace(tmp, target)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        with open(target, "wb") as f:        # e.g. file locked against rename on Windows
            f.write(data)


def set_properties(path, updates):
    """Set keys in a .properties file, keeping everything else as is."""
    if os.path.isfile(path):
        text, enc, nl = read_text_file(path)
    else:
        text, enc, nl = "", "utf-8", "\r\n" if IS_WIN else "\n"
    out, seen = [], set()
    for line in text.split("\n") if text else []:
        m = re.match(r"\s*([\w.\-]+)\s*[=:]", line)
        if m and m.group(1) in updates:
            key = m.group(1)
            if key not in seen:
                out.append("%s=%s" % (key, updates[key]))
                seen.add(key)
            continue
        out.append(line)
    missing = [k for k in updates if k not in seen]
    if missing:
        while out and out[-1].strip() == "":
            out.pop()
        out += ["", "# Low-RAM settings added by %s" % APP_NAME]
        out += ["%s=%s" % (k, updates[k]) for k in missing]
        out.append("")
    write_text_file(path, "\n".join(out), enc, nl)


def norm_path(path):
    return os.path.normcase(os.path.realpath(path))


def mask_comments(text):
    """Blank out // and /* */ comments without changing offsets."""
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def find_field(pattern, text):
    m = re.search(pattern, text)
    if not m:
        return None
    for g in range(1, (m.lastindex or 0) + 1):
        if m.group(g) is not None:
            return m.start(g), m.end(g), m.group(g)
    return None


def classify_line(line):
    m = LOGCAT_RE.match(line)
    if m:
        level = m.group(1)
        return "t_error" if level in "EF" else "t_warn" if level == "W" else None
    low = line.lower()
    if (line.startswith(("e: ", "FAILURE", "* What went wrong", "BUILD FAILED", "Exception"))
            or "error:" in low or "failed to" in low):
        return "t_error"
    if line.startswith("w: ") or "warning:" in low:
        return "t_warn"
    if "BUILD SUCCESSFUL" in line or line.startswith("Success"):
        return "t_ok"
    if line.startswith("$ "):
        return "t_cmd"
    return None


# --------------------------------------------------------------------------
# Helpers: external tools and processes
# --------------------------------------------------------------------------
def exe(name):
    return name + (".exe" if IS_WIN else "")


def fmt_cmd(args):
    return subprocess.list2cmdline(args) if IS_WIN else " ".join(shlex.quote(a) for a in args)


def popen_kwargs():
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
              text=True, encoding="utf-8", errors="replace")
    if IS_WIN:
        kw["creationflags"] = NO_WINDOW
    else:
        kw["start_new_session"] = True     # lets us kill the whole process group
    return kw


def run_capture(args, timeout=20, env=None):
    """Run a short command; return (returncode, output)."""
    try:
        r = subprocess.run(args, timeout=timeout, env=env, **popen_kwargs())
        return r.returncode, r.stdout or ""
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


def kill_process_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def read_local_sdk_dir(project):
    try:
        with open(os.path.join(project, "local.properties"), "r", encoding="utf-8") as f:
            m = re.search(r"^\s*sdk\.dir\s*[=:]\s*(.+?)\s*$", f.read(), re.M)
    except OSError:
        return None
    return m.group(1).replace("\\:", ":").replace("\\\\", "\\") if m else None


def sdk_dirs(project):
    dirs = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if project:
        dirs.append(read_local_sdk_dir(project))
    if IS_WIN:
        dirs.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk"))
    elif IS_MAC:
        dirs.append(os.path.expanduser("~/Library/Android/sdk"))
    else:
        dirs.append(os.path.expanduser("~/Android/Sdk"))
    return [d for d in dirs if d]


def find_adb(project):
    found = shutil.which("adb")
    if found:
        return found
    for d in sdk_dirs(project):
        p = os.path.join(d, "platform-tools", exe("adb"))
        if os.path.isfile(p):
            return p
    return None


def studio_jdk_dirs():
    bases = []
    if IS_WIN:
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if root:
                bases += [os.path.join(root, "Android", "Android Studio"), os.path.join(root, "Android Studio")]
    elif IS_MAC:
        bases.append("/Applications/Android Studio.app/Contents")
    else:
        bases += ["/opt/android-studio", os.path.expanduser("~/android-studio"),
                  "/usr/local/android-studio", "/snap/android-studio/current"]
    return [os.path.join(b, sub) for b in bases for sub in ("jbr", "jre")]


def find_java_home():
    """JAVA_HOME to pass to Gradle, or None if JAVA_HOME / PATH java already work."""
    jh = os.environ.get("JAVA_HOME")
    if jh and os.path.isfile(os.path.join(jh, "bin", exe("java"))):
        return None
    if shutil.which("java"):
        return None
    for d in studio_jdk_dirs():
        if os.path.isfile(os.path.join(d, "bin", exe("java"))):
            return d
    return None


def find_keytool():
    found = shutil.which("keytool")
    if found:
        return found
    for d in [os.environ.get("JAVA_HOME")] + studio_jdk_dirs():
        if d and os.path.isfile(os.path.join(d, "bin", exe("keytool"))):
            return os.path.join(d, "bin", exe("keytool"))
    return None


def ensure_adb_server(adb):
    """Start adb's server with no pipes attached; otherwise the background server can inherit
    our stdout pipe and the first adb command never finishes (common on Windows)."""
    try:
        kw = {"creationflags": NO_WINDOW} if IS_WIN else {}
        subprocess.run([adb, "start-server"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30, **kw)
    except (OSError, subprocess.SubprocessError):
        pass


# ----- clickable locations in Build / Logcat output -----
_BUILD_LINK_RES = [
    # Kotlin K2:  e: file:///C:/proj/app/src/main/java/a/Main.kt:12:5 Unresolved reference
    re.compile(r"^[ew]: (?P<path>file:/+\S+?\.(?:kts?|java)):(?P<line>\d+):(?P<col>\d+)"),
    # Kotlin K1:  e: C:\proj\Main.kt: (12, 5): Unresolved reference
    re.compile(r"^[ew]: (?P<path>.+?\.(?:kts?|java)): \((?P<line>\d+), (?P<col>\d+)\)"),
    # javac:      C:\proj\Main.java:12: error: cannot find symbol
    re.compile(r"^(?P<path>(?:[A-Za-z]:)?[^:\s][^:]*\.java):(?P<line>\d+): (?:error|warning)"),
    # AAPT:       ERROR: C:\proj\res\layout\a.xml:12: AAPT: error: ...
    re.compile(r"(?:ERROR|WARNING):\s*(?P<path>(?:[A-Za-z]:)?[^:\s][^:]*\.xml):(?P<line>\d+)"),
    # Gradle:     Build file 'C:\proj\app\build.gradle.kts' line: 12
    re.compile(r"Build file '(?P<path>[^']+)' line: (?P<line>\d+)"),
]
STACK_FRAME_RE = re.compile(r"\bat (?P<cls>[\w$.]+)\.[\w$<>-]+\((?P<file>[\w$-]+\.(?:kt|java)):(?P<line>\d+)\)")


def file_uri_to_path(uri):
    if not uri.startswith("file:"):
        return uri
    path = urllib.parse.unquote(urllib.parse.urlparse(uri).path)
    if re.match(r"^/[A-Za-z]:", path):        # /C:/x -> C:/x on Windows
        path = path[1:]
    return os.path.normpath(path)


def parse_build_link(line):
    """(start, end, path, line, col) for a compiler/AAPT/Gradle error line, else None."""
    if ":" not in line:
        return None
    for rx in _BUILD_LINK_RES:
        m = rx.search(line)
        if m:
            col = int(m.group("col")) if "col" in m.groupdict() and m.group("col") else 1
            return m.start("path"), m.end(), file_uri_to_path(m.group("path")), int(m.group("line")), col
    return None


def is_error_line(line):
    return line.startswith("e: ") or ": error:" in line or "ERROR:" in line or "AAPT: error" in line
