"""Builds a throw-away Android project plus fake adb / gradlew / scrcpy / LSP tools for the tests.
Works on Windows (.bat shims) and Linux/macOS (shell shims)."""
import os
import shutil
import stat
import sys

IS_WIN = os.name == "nt"
PY = sys.executable

FAKE_ADB = r'''
import os, shlex, shutil, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
FS = os.path.join(HERE, "devicefs")          # the fake phone's files
log = os.path.join(HERE, "adb_calls.log")
with open(log, "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
args = sys.argv[1:]
serial = ""
if args[:1] == ["-s"]:
    serial, args = args[1], args[2:]
cmd = args[0] if args else ""
small_flag = os.path.join(HERE, "emu_small_running")
def local(path):
    return os.path.join(FS, *[p for p in path.split("/") if p])
def ls(path):
    p = local(path)
    if not os.path.isdir(p):
        print("ls: %s: No such file or directory" % path)
        return 1
    print("total 8")
    for name in sorted(os.listdir(p)):
        full = os.path.join(p, name)
        d = os.path.isdir(full)
        print("%s 2 u0_a1 u0_a1 %8d 2024-05-06 10:11 %s" % ("drwxrwx--x" if d else "-rw-rw----",
                                                            4096 if d else os.path.getsize(full), name))
    return 0
def shell(words):
    if words[:1] == ["run-as"]:
        pkg, words = words[1], words[2:]
        if pkg != "com.example.demo.debug" and pkg != "com.example.demo":
            print("run-as: package not debuggable: " + pkg)
            return 1
    if not words:
        return 0
    c = words[0]
    if c == "pidof":
        print(4321)
    elif c == "monkey":
        print("Events injected: 1")
    elif c == "am":
        print("")
    elif c == "getprop":
        print("1")
    elif c == "ls":
        return ls(words[-1])
    elif c == "rm":
        target = local(words[-1])
        if os.path.isdir(target):
            shutil.rmtree(target)
        elif os.path.exists(target):
            os.remove(target)
    elif c == "cp":
        shutil.copy(local(words[1]), local(words[2]))
    elif c == "cat":
        sys.stdout.buffer.write(open(local(words[1]), "rb").read())
    elif c == "pm":
        print("package:com.example.demo.debug")
        print("package:com.other.app")
    elif c == "screenrecord":
        rec = os.path.join(HERE, "recording")
        open(rec, "w").close()
        start = time.time()
        while os.path.exists(rec) and time.time() - start < 20:
            time.sleep(0.05)
        os.makedirs(local("/sdcard"), exist_ok=True)
        open(local(words[-1]), "wb").write(b"\x00\x00\x00\x18ftypmp42 fake video")
    elif c == "pkill":
        rec = os.path.join(HERE, "recording")
        if os.path.exists(rec):
            os.remove(rec)
    return 0
if cmd == "start-server":
    sys.exit(0)
if cmd == "devices":
    print("List of devices attached")
    print("emulator-5554          device product:sdk model:Pixel_7 device:x transport_id:1")
    if os.path.exists(small_flag):
        print("emulator-5556          device product:sdk model:Small_Phone device:y transport_id:3")
    print("ABC123   unauthorized usb:1")
    print("")
elif cmd == "connect":
    print("connected to " + args[1])
elif cmd == "emu":
    if args[1:3] == ["avd", "name"]:
        print({"emulator-5554": "Pixel_7_API_34", "emulator-5556": "Small_Phone_API_30"}.get(serial, "?"))
        print("OK")
    elif args[1:2] == ["kill"]:
        if serial == "emulator-5556" and os.path.exists(small_flag):
            os.remove(small_flag)
        print("OK: killing emulator, bye bye")
elif cmd == "exec-out":
    words = args[1:] if len(args) > 2 else shlex.split(args[1])
    if words[:2] == ["screencap", "-p"]:
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (108, 240), (30, 120, 200)).save(buf, "PNG")
        sys.stdout.buffer.write(buf.getvalue())
    else:
        sys.exit(shell(words))
elif cmd == "pull":
    src, dst = local(args[1]), args[2]
    if not os.path.exists(src):
        print("adb: error: remote object '%s' does not exist" % args[1])
        sys.exit(1)
    if os.path.isdir(src):
        shutil.copytree(src, os.path.join(dst, os.path.basename(src)) if os.path.isdir(dst) else dst)
    else:
        shutil.copy(src, dst)
    print("%s: 1 file pulled." % args[1])
elif cmd == "push":
    dst = local(args[2])
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy(args[1], dst)
    print("%s: 1 file pushed." % args[1])
elif cmd == "shell":
    words = args[1:] if len(args) > 2 else shlex.split(args[1]) if len(args) > 1 else []
    sys.exit(shell(words))
elif cmd == "logcat":
    crash = os.path.join(HERE, "crash_now")
    n = 0
    while True:
        n += 1
        print("12-02 19:03:01.123  4321  4321 E MyTag: error line %d" % n)
        print("12-02 19:03:01.124  4321  4321 I MyTag: info %d" % n)
        if n == 5 and os.path.exists(crash):
            print("12-02 19:03:02.000  4321  4321 E AndroidRuntime: FATAL EXCEPTION: main")
            print("12-02 19:03:02.000  4321  4321 E AndroidRuntime: Process: com.example.demo.debug, PID: 4321")
            print("12-02 19:03:02.000  4321  4321 E AndroidRuntime: java.lang.NullPointerException: boom")
            print("12-02 19:03:02.000  4321  4321 E AndroidRuntime: \tat com.example.demo.MainActivity.hello(MainActivity.kt:6)")
            print("12-02 19:03:02.000  4321  4321 E AndroidRuntime: \tat android.app.Activity.performCreate(Activity.java:8000)")
        sys.stdout.flush()
        time.sleep(0.05)
'''

FAKE_SDKMANAGER = r'''
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
answers = sys.stdin.read()
with open(os.path.join(HERE, "sdkmanager_calls.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + " | answered y: %s\n" % ("y" in answers))
root = next(a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--sdk_root="))
for pkg in sys.argv[1:]:
    if pkg.startswith("--"):
        continue
    folder = os.path.join(root, *pkg.split(";"))
    os.makedirs(folder, exist_ok=True)
    print("Installing " + pkg)
if "--licenses" in sys.argv:
    print("All SDK package licenses accepted")
print("done")
'''

FAKE_EMULATOR = r'''
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "emulator_calls.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1:] == ["-list-avds"]:
    print("INFO    | Storing crashdata in: /tmp/x")
    print("Pixel_7_API_34")
    print("Small_Phone_API_30")
    sys.exit(0)
print("INFO    | Android emulator version 35.1")
sys.stdout.flush()
open(os.path.join(HERE, "emu_small_running"), "w").close()
time.sleep(30)
'''

FAKE_GRADLE = r'''
import os, sys, zipfile
print("fake gradle args: " + " ".join(sys.argv[1:]))
print("ANDROID_SERIAL=" + os.environ.get("ANDROID_SERIAL", ""))
print("JAVA_HOME=" + os.environ.get("JAVA_HOME", ""))
proj = os.getcwd()
if "--stop" in sys.argv:
    print("Stopping Daemon(s)")
    sys.exit(0)
fail_text = os.path.join(proj, ".fake_fail_text")
if os.path.exists(fail_text):          # the tests choose the error message
    print(open(fail_text, encoding="utf-8").read())
    print("BUILD FAILED in 1s")
    sys.exit(1)
if os.path.exists(os.path.join(proj, ".fake_fail")):
    path = os.path.join(proj, "app", "src", "main", "java", "com", "example", "demo", "MainActivity.kt")
    uri = "file:///" + path.replace(os.sep, "/").lstrip("/")
    print("> Task :app:compileDebugKotlin FAILED")
    print("e: %s:6:19 Unresolved reference 'printlnx'." % uri)
    print("w: %s:5:9 Variable 'url' is never used" % uri)
    print("FAILURE: Build failed with an exception.")
    print("BUILD FAILED in 2s")
    sys.exit(1)
for i in (1, 2, 3):
    print("> Task :app:step%d" % i)
print("w: some warning")
for task in sys.argv[1:]:
    for kind, folder, name in (("assembleDebug", "apk/debug", "app-debug.apk"),
                               ("assembleRelease", "apk/release", "app-release.apk"),
                               ("bundleRelease", "bundle/release", "app-release.aab")):
        if task.endswith(kind):
            out = os.path.join(proj, "app", "build", "outputs", *folder.split("/"))
            os.makedirs(out, exist_ok=True)
            prefix = "base/" if name.endswith(".aab") else ""
            with zipfile.ZipFile(os.path.join(out, name), "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(prefix + "classes.dex" if not prefix else "base/dex/classes.dex", os.urandom(300000))
                z.writestr(prefix + "res/layout/activity_main.xml", "<x/>" * 2000)
                z.writestr(prefix + "lib/arm64-v8a/libfoo.so", os.urandom(150000))
                z.writestr(prefix + "assets/data.json", "{}" * 5000)
                z.writestr("META-INF/MANIFEST.MF", "x" * 100)
                if not prefix:
                    z.writestr("resources.arsc", os.urandom(20000))
print("BUILD SUCCESSFUL in 1s")
'''

FAKE_SCRCPY = r'''
import os, sys, time
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scrcpy_calls.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + " ADB=" + os.environ.get("ADB", "") + "\n")
print("scrcpy fake: mirroring")
sys.stdout.flush()
time.sleep(1)
'''

# Minimal LSP server: reports an error on any line containing "ERROR_HERE" and offers 2 completions.
FAKE_LSP = r'''
import json, sys
inp, out = sys.stdin.buffer, sys.stdout.buffer
def send(msg):
    data = json.dumps(msg).encode("utf-8")
    out.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
    out.flush()
def read():
    length = None
    while True:
        line = inp.readline()
        if not line:
            sys.exit(0)
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    return json.loads(inp.read(length))
def diagnose(uri, text):
    diags = []
    for i, line in enumerate(text.split("\n")):
        c = line.find("ERROR_HERE")
        if c >= 0:
            diags.append({"range": {"start": {"line": i, "character": c}, "end": {"line": i, "character": c + 10}},
                          "severity": 1, "message": "Unresolved reference: ERROR_HERE"})
    send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": {"uri": uri, "diagnostics": diags}})
while True:
    msg = read()
    m = msg.get("method")
    if m == "initialize":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {"textDocumentSync": 1,
              "completionProvider": {"triggerCharacters": ["."]}}}})
    elif m == "textDocument/didOpen":
        d = msg["params"]["textDocument"]; diagnose(d["uri"], d["text"])
    elif m == "textDocument/didChange":
        diagnose(msg["params"]["textDocument"]["uri"], msg["params"]["contentChanges"][-1]["text"])
    elif m == "textDocument/completion":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"isIncomplete": False, "items": [
            {"label": "setContentView", "kind": 2}, {"label": "savedInstanceState", "kind": 6}]}})
    elif m == "shutdown":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
    elif m == "exit":
        sys.exit(0)
'''

MAIN_KT = (b'package com.example.demo\r\n\r\n// main activity\r\nclass MainActivity {\r\n'
           b'    val url = "https://example.com" // real comment\r\n    fun hello() = println("hello hello")\r\n}\r\n')

APP_GRADLE = '''plugins {
    alias(libs.plugins.android.application)
}
// versionCode = 999  (commented, must be ignored)
android {
    namespace = "com.example.demo"
    compileSdk = 34
    defaultConfig {
        applicationId = "com.example.demo"
        minSdk = 24
        targetSdk = 34
        versionCode = 3
        versionName = "1.2"
    }
    buildTypes {
        release {
            isMinifyEnabled = false
        }
        debug {
            applicationIdSuffix = ".debug"
        }
        create("staging") {
            initWith(getByName("debug"))
        }
    }
}
'''


MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="@string/app_name">
        <activity android:name=".Settings" android:exported="false" />
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

VECTOR = """<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="24dp" android:height="24dp"
    android:viewportWidth="24" android:viewportHeight="24">
    <path android:fillColor="@color/brand" android:pathData="M12,2L22,22L2,22Z" />
</vector>
"""


def _make_writable_and_retry(func, path, _exc):
    # Git marks its object files read-only; on Windows shutil.rmtree can't delete those without this.
    for p in (path, os.path.dirname(path)):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if os.path.isdir(p) else 0))
        except OSError:
            pass
    func(path)


def rmtree(path):
    """Delete a folder completely, including read-only files. Raises if something is still left."""
    if not os.path.exists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)
    if os.path.exists(path):
        raise RuntimeError("Could not delete %s - close any program using it and run the tests again." % path)


def _shim(tools, name, script):
    if IS_WIN:
        path = os.path.join(tools, name + ".bat")
        with open(path, "w") as f:
            f.write('@"%s" "%s" %%*\r\n' % (PY, script))
    else:
        path = os.path.join(tools, name)
        with open(path, "w") as f:
            f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (PY, script))
        os.chmod(path, 0o755)
    return path


def make_png(path, size, color):
    from PIL import Image
    Image.new("RGBA", size, color).save(path)


def create(base):
    """Create base/proj (Android project) and base/tools (fake CLIs). Returns dict of paths."""
    rmtree(base)
    proj, tools, home = os.path.join(base, "proj"), os.path.join(base, "tools"), os.path.join(base, "home")
    for d in (tools, home):
        os.makedirs(d)
    j = lambda *p: os.path.join(proj, *p)
    for d in ("app/src/main/java/com/example/demo", "app/src/test/java/com/example/demo", "app/src/main/res/mipmap-hdpi",
              "app/src/main/res/mipmap-xhdpi", "app/src/main/res/mipmap-anydpi-v26", "app/src/main/res/values",
              "app/src/main/res/values-hi", "app/src/main/res/drawable", "gradle"):
        os.makedirs(j(*d.split("/")))
    files = {
        "settings.gradle.kts": 'rootProject.name = "Demo"\ninclude(":app")\n',
        "build.gradle.kts": "plugins { }\n",
        "gradle.properties": "org.gradle.jvmargs=-Xmx4g\n# comment\nandroid.useAndroidX=true\n",
        "gradle/libs.versions.toml": '[versions]\nagp = "8.7.3"\n',
        "app/build.gradle.kts": APP_GRADLE,
        "app/src/main/AndroidManifest.xml": MANIFEST,
        "app/src/main/res/values/strings.xml": '<resources>\n    <string name="app_name">Demo</string>\n</resources>\n',
        "app/src/main/res/values/colors.xml": '<resources>\n    <color name="brand">#FF3574F0</color>\n</resources>\n',
        "app/src/main/res/drawable/ic_arrow.xml": VECTOR,
        "app/src/main/res/values-hi/strings.xml": '<resources><string name="app_name">Demo</string></resources>\n',
        "app/src/main/res/mipmap-anydpi-v26/ic_launcher.xml": "<adaptive-icon/>\n",
        "app/src/test/java/com/example/demo/ExampleTest.kt": "class ExampleTest\n",
    }
    for rel, text in files.items():
        with open(j(*rel.split("/")), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    with open(j("app/src/main/java/com/example/demo/MainActivity.kt"), "wb") as f:
        f.write(MAIN_KT)
    for i in range(1, 15):
        with open(j("app/src/main/java/com/example/demo/F%d.kt" % i), "w") as f:
            f.write("// file %d\n" % i)
    make_png(j("app/src/main/res/mipmap-hdpi/ic_launcher.webp"), (72, 72), (255, 0, 0, 255))
    make_png(j("app/src/main/res/mipmap-xhdpi/ic_launcher.webp"), (96, 96), (255, 0, 0, 255))
    make_png(j("app/src/main/res/mipmap-hdpi/other.png"), (10, 10), (0, 0, 0, 0))
    make_png(os.path.join(base, "src_icon.png"), (600, 400), (0, 128, 255, 255))

    scripts = {}
    for name, code in (("fake_adb.py", FAKE_ADB), ("fake_gradle.py", FAKE_GRADLE),
                       ("fake_scrcpy.py", FAKE_SCRCPY), ("fake_lsp.py", FAKE_LSP),
                       ("fake_emulator.py", FAKE_EMULATOR)):
        scripts[name] = os.path.join(tools, name)
        with open(scripts[name], "w", encoding="utf-8") as f:
            f.write(code)
    _shim(tools, "adb", scripts["fake_adb.py"])
    scrcpy = _shim(tools, "scrcpy", scripts["fake_scrcpy.py"])
    _shim(tools, "emulator", scripts["fake_emulator.py"])
    # the fake phone's files (Device Explorer)
    for rel, data in (("sdcard/Download/notes.txt", b"hello from the phone\n"), ("sdcard/DCIM/.keep", b""),
                      ("data/data/com.example.demo.debug/files/state.json", b'{"ok": true}\n'),
                      ("data/local/tmp/.keep", b"")):
        path = os.path.join(tools, "devicefs", *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    # a fake Android SDK (platforms, build tools, sdkmanager) and a fake JDK 17
    sdk = os.path.join(base, "sdk")
    for d in ("platforms/android-34", "platforms/android-36", "build-tools/35.0.0", "platform-tools"):
        os.makedirs(os.path.join(sdk, *d.split("/")))
    sm_dir = os.path.join(sdk, "cmdline-tools", "latest", "bin")
    os.makedirs(sm_dir)
    sm_script = os.path.join(tools, "fake_sdkmanager.py")
    with open(sm_script, "w", encoding="utf-8") as f:
        f.write(FAKE_SDKMANAGER.replace("HERE = os.path.dirname(os.path.abspath(__file__))",
                                        "HERE = %r" % tools))
    _shim(sm_dir, "sdkmanager", sm_script)
    jdk = os.path.join(home, ".jdks", "jdk-17.0.12")
    os.makedirs(os.path.join(jdk, "bin"))
    with open(os.path.join(jdk, "release"), "w") as f:
        f.write('IMPLEMENTOR="Eclipse Adoptium"\nJAVA_VERSION="17.0.12"\n')
    open(os.path.join(jdk, "bin", "java.exe" if IS_WIN else "java"), "w").close()
    # Android Virtual Devices
    avd = os.path.join(home, ".android", "avd")
    for name, ram, api in (("Pixel_7_API_34", "4096M", 34), ("Small_Phone_API_30", "2048", 30)):
        os.makedirs(os.path.join(avd, name + ".avd"))
        with open(os.path.join(avd, name + ".ini"), "w") as f:
            f.write("path=%s\n" % os.path.join(avd, name + ".avd"))
        with open(os.path.join(avd, name + ".avd", "config.ini"), "w") as f:
            f.write("hw.ramSize=%s\nimage.sysdir.1=system-images/android-%d/google_apis/x86_64/\n"
                    "avd.ini.displayname=%s\n" % (ram, api, name.replace("_", " ")))
    # project wrapper: gradlew.bat on Windows; gradlew (deliberately NOT executable) elsewhere
    if IS_WIN:
        with open(j("gradlew.bat"), "w") as f:
            f.write('@"%s" "%s" %%*\r\n' % (PY, scripts["fake_gradle.py"]))
    else:
        with open(j("gradlew"), "w") as f:
            f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (PY, scripts["fake_gradle.py"]))
        os.chmod(j("gradlew"), 0o644)
    return {"base": base, "proj": proj, "tools": tools, "home": home, "scrcpy": scrcpy,
            "lsp_cmd": '"%s" "%s"' % (PY, scripts["fake_lsp.py"]),
            "adb_log": os.path.join(tools, "adb_calls.log"), "scrcpy_log": os.path.join(tools, "scrcpy_calls.log"),
            "crash_flag": os.path.join(tools, "crash_now"), "avd_home": avd,
            "devicefs": os.path.join(tools, "devicefs"), "emulator_log": os.path.join(tools, "emulator_calls.log"),
            "sdk": sdk, "jdk17": jdk, "sdkmanager_log": os.path.join(tools, "sdkmanager_calls.log")}


def serve(folder):
    """Serve a folder over HTTP on 127.0.0.1 (fake Maven repositories, fake GitHub Releases API).
    Returns the base URL; the server runs in a daemon thread until the tests exit."""
    import functools
    import http.server
    import threading

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    handler = functools.partial(Quiet, directory=folder)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for var in ("NO_PROXY", "no_proxy"):        # never send these requests through a proxy
        os.environ[var] = ",".join(x for x in (os.environ.get(var), "127.0.0.1", "localhost") if x)
    return "http://127.0.0.1:%d" % server.server_address[1]


def write_maven_metadata(repo_dir, group, name, versions):
    folder = os.path.join(repo_dir, *group.split("."), name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "maven-metadata.xml"), "w", encoding="utf-8") as f:
        f.write("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<metadata><groupId>%s</groupId><artifactId>%s</artifactId>"
                "<versioning><versions>%s</versions></versioning></metadata>\n"
                % (group, name, "".join("<version>%s</version>" % v for v in versions)))
