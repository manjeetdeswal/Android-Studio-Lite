"""Stop everything Studio Lite started when it closes.

Every process Studio Lite starts gets STUDIO_LITE_SESSION=<id> in its environment, and passes it on to the
processes *it* starts: the Gradle daemon (started by gradlew), the Kotlin compile daemon (started by the
Gradle daemon), the language server's java, the emulator's qemu, the adb server. Those daemons detach from
us, so killing the processes we started directly isn't enough - on close we look for any process that
carries our id and is one of the Android tools, and stop it.

Not stopped: anything without our id (Gradle daemons Android Studio started, an emulator started from
Android Studio, an adb server something else started) and programs that aren't build tools even if we
started them (a browser or file manager opened from Studio Lite).
"""
import os
import re
import secrets
import signal
import subprocess
import sys
import time

from .config import IS_WIN, NO_WINDOW

try:
    import psutil
except ImportError:
    psutil = None

SESSION_VAR = "STUDIO_LITE_SESSION"
# process names (without .exe) of the tools we stop
TOOL_RE = re.compile(r"^(java|javaw|adb|emulator\d*|emulator64-[\w-]+|qemu-system-[\w-]+|crashpad_handler?|netsimd"
                     r"|scrcpy|sdkmanager|avdmanager|gradle|kotlin[\w-]*|kotlinc?)$", re.I)
EMULATOR_RE = re.compile(r"^(emulator\d*|emulator64-[\w-]+|qemu-system-[\w-]+)$", re.I)
IS_LINUX = sys.platform.startswith("linux")


def mark_session():
    """Give this process (and so everything it starts) a session id. Returns it."""
    if not os.environ.get(SESSION_VAR, "").startswith("%d-" % os.getpid()):
        os.environ[SESSION_VAR] = "%d-%s" % (os.getpid(), secrets.token_hex(4))
    return os.environ[SESSION_VAR]


def can_find_processes():
    return psutil is not None or IS_LINUX


def _name(name):
    name = os.path.basename(name or "")
    return name[:-4] if name.lower().endswith(".exe") else name


def _linux_processes():
    """[(pid, name, environ dict or None)] from /proc."""
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/comm" % pid) as f:
                name = f.read().strip()
            try:
                with open("/proc/%s/environ" % pid, "rb") as f:
                    raw = f.read()
                env = dict(item.split("=", 1) for item in raw.decode("utf-8", "replace").split("\0") if "=" in item)
            except OSError:
                env = None
            out.append((int(pid), name, env))
        except (OSError, ValueError):
            continue
    return out


def session_processes(session=None):
    """[(pid, name)] of tool processes (not us) that carry our session id, emulators first."""
    session = session or os.environ.get(SESSION_VAR)
    if not session:
        return []
    me, found = os.getpid(), []
    if psutil is not None:
        for p in psutil.process_iter(["pid", "name"]):
            try:
                pid, name = p.info["pid"], _name(p.info["name"])
                if pid == me or not TOOL_RE.match(name):
                    continue
                if p.environ().get(SESSION_VAR) == session:
                    found.append((pid, name))
            except (psutil.Error, OSError):
                continue
    elif IS_LINUX:
        for pid, name, env in _linux_processes():
            if pid != me and TOOL_RE.match(name) and env and env.get(SESSION_VAR) == session:
                found.append((pid, name))
    found.sort(key=lambda item: not EMULATOR_RE.match(item[1]))
    return found


def _alive(pid):
    if psutil is not None:
        try:
            p = psutil.Process(pid)
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:                                        # a zombie still "exists" until reaped
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _signal(pid, hard):
    try:
        if psutil is not None:
            p = psutil.Process(pid)
            p.kill() if hard else p.terminate()
        elif IS_WIN:
            subprocess.run(["taskkill", "/PID", str(pid)] + (["/F"] if hard else []), stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        else:
            os.kill(pid, signal.SIGKILL if hard else signal.SIGTERM)
    except Exception:
        pass


def stop_pids(pids, grace=3.0):
    """Ask the processes to exit, force the ones still running after `grace` seconds. Returns the pids that
    were running."""
    pids = [p for p in pids if _alive(p)]
    for pid in pids:
        _signal(pid, hard=False)
    deadline = time.time() + grace
    while time.time() < deadline and any(_alive(p) for p in pids):
        time.sleep(0.1)
    for pid in pids:
        if _alive(pid):
            _signal(pid, hard=True)
    return pids


def wait_exit(procs, timeout):
    """Wait until all subprocess.Popen objects have exited (or the timeout passes)."""
    deadline = time.time() + timeout
    for proc in procs:
        try:
            proc.wait(max(0.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            pass
