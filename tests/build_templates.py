"""Build the New Project templates for real: generate each one exactly as File > New Project does,
then run the Gradle wrapper on it. Needs a JDK 17+, the Android SDK (ANDROID_HOME) and internet.

    python tests/build_templates.py [output folder] [--tasks assembleDebug testDebugUnitTest] [--check-online]

--check-online also asks the real Google Maven / Maven Central / Gradle Plugin Portal and GitHub Releases
(what Tools > Check Dependency Updates and the update notifier use) and fails if a template dependency
can't be found there.
GitHub Actions runs this in .github/workflows/templates.yml.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

# Windows consoles default to cp1252, which can't print names like "\u2630" or "\u2705": always write UTF-8
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio_lite import deps, updates, wizard  # noqa: E402

IS_WIN = os.name == "nt"
SUMMARY = os.environ.get("GITHUB_STEP_SUMMARY")


def emit(text, tag=None):
    print(("[%s] " % tag if tag else "") + text, flush=True)


def summary(line):
    print(line, flush=True)
    if SUMMARY:
        with open(SUMMARY, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def build(template, out, tasks):
    slug = "views" if "Views" in template else "compose"
    dest = os.path.join(out, slug)
    shutil.rmtree(dest, ignore_errors=True)
    name = "Lite %s" % slug.capitalize()
    wizard.create_project(dest, name, "com.example.lite" + slug, 24, template)
    if not os.path.isfile(os.path.join(dest, "local.properties")):
        emit("No Android SDK found (set ANDROID_HOME); Gradle will fail.", "t_warn")
    if not wizard.install_wrapper(dest, [], emit):
        return False, "could not get the Gradle wrapper", 0
    gradlew = os.path.join(dest, "gradlew.bat" if IS_WIN else "gradlew")
    cmd = [gradlew] + tasks + ["--no-daemon", "--stacktrace", "--warning-mode", "all"]
    emit("$ " + " ".join(cmd))
    start = time.time()
    rc = subprocess.run(cmd, cwd=dest, stdin=subprocess.DEVNULL).returncode
    took = time.time() - start
    apk = os.path.join(dest, "app", "build", "outputs", "apk", "debug", "app-debug.apk")
    if rc != 0:
        return False, "Gradle exit code %d" % rc, took
    if "assembleDebug" in tasks and not os.path.isfile(apk):
        return False, "no app-debug.apk", took
    size = os.path.getsize(apk) // 1024 if os.path.isfile(apk) else 0
    return True, "app-debug.apk %d KB" % size if size else "ok", took


def check_online(out):
    """Every dependency of the generated templates must be found in the real repositories."""
    ok = True
    for slug in ("views", "compose"):
        root = os.path.join(out, slug)
        if not os.path.isdir(root):
            continue
        ups, current, problems = deps.check_updates(root)
        summary("\n**Dependency lookups (%s):** %d up to date, %d newer available, %d problems"
                % (slug, len(current), len(ups), len(problems)))
        for u in ups:
            summary("- %s: %s -> %s%s" % (u["label"], u["current"], u["latest"], " (major)" if u["major"] else ""))
        for p in problems:
            summary("- PROBLEM %s %s: %s" % (p["label"], p["current"], p["problem"]))
            ok = False
    try:
        rel = updates.latest_release()
        summary("\n**Update notifier:** latest release on GitHub: %s" % (rel["version"] if rel else "none yet"))
    except (OSError, ValueError) as e:
        summary("\n**Update notifier:** GitHub Releases check failed: %s" % e)
        ok = False
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default=os.path.join(tempfile.gettempdir(), "studio_lite_templates"))
    ap.add_argument("--tasks", nargs="+", default=["assembleDebug", "testDebugUnitTest"])
    ap.add_argument("--only", choices=["views", "compose"])
    ap.add_argument("--check-online", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    summary("## New Project templates\n")
    summary("| Template | Result | Time |")
    summary("|---|---|---|")
    failed = []
    for template in wizard.TEMPLATES:
        if args.only and args.only not in template.lower():
            continue
        ok, detail, took = build(template, args.out, args.tasks)
        summary("| %s | %s %s | %d s |" % (template, "✅" if ok else "❌", detail, took))
        if not ok:
            failed.append(template)
    if args.check_online and not check_online(args.out):
        failed.append("online checks")
    summary("\nVersions used: AGP %(agp)s, Kotlin %(kotlin)s, Gradle %(gradle)s, compileSdk %(compileSdk)s"
            % wizard.VERSIONS)
    if failed:
        summary("\n**Failed:** " + ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
