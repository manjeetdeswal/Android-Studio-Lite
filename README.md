# Studio Lite

A lightweight Android IDE for 8 GB laptops, laid out like Android Studio. Runs on Windows, Linux and macOS.

## Download

Get the latest build for Windows, Linux or macOS from the
[Releases page](https://github.com/manjeetdeswal/Android-Studio-Lite/releases). No Python needed.

## Run from source

```
pip install -r requirements.txt
python main.py                 (Windows: or double-click run_studio_lite.bat)
```

You also need a JDK 17+ (or Android Studio's bundled `jbr`) and the Android SDK platform-tools (`adb`).
Studio Lite finds them on PATH, in `ANDROID_HOME`, in `local.properties` or in Android Studio's install folder.

## What's inside

| Area | Features |
|---|---|
| Editor | Kotlin/Java/XML/Gradle/TOML colours, line numbers, Find (Ctrl+F), auto-closing brackets and quotes, bracket matching, Ctrl+/ comment, Ctrl+D duplicate line, Alt+Shift+Up/Down move line, Ctrl+G go to line, word completion (Ctrl+Space), live templates (type `logd`, `toast`, `comp`, `prev`, `vm`, `tag`, `fori`... then Tab; missing imports are added), images open as pictures and vector drawables get a live preview |
| Navigation | Go to Declaration (Ctrl+B or Ctrl+Click, also `R.string.x` / `@drawable/x`), Find Usages (Alt+F7), File Structure (Ctrl+F12), Back / Forward (Ctrl+Alt+Left / Right), Go to File (Ctrl+Shift+N, `Name:42` jumps to a line), Find in Files (Ctrl+Shift+F), Select Opened File (Alt+F1), Android and Project views, session restore. A newly opened project shows its launcher activity |
| Refactor | Replace in Files (Ctrl+Shift+R) and Rename (Shift+F6, also on the editor's right-click menu): a preview in the Find window where you untick lines (Space or click the box) before replacing. Rename changes whole words with the same case in Kotlin/Java/XML/Gradle files and renames `Foo.kt` when it renames class `Foo`. Files keep their encoding and line endings; open files change in the editor, so Ctrl+Z undoes it |
| Build | Make (Ctrl+F9), Run (Shift+F10), build variants, Gradle tasks window, clickable compiler errors, "Build failed: N errors" summary. A failed build shows a one-click fix for the usual problems: missing SDK platform or build tools, licences not accepted, wrong JDK, "needs compileSdk 36", Gradle out of memory, Gradle too old, SDK location, offline mode. Tools > SDK Manager lists and installs SDK packages and picks the Gradle JDK |
| Devices | Device Manager with an emulator launcher (low-RAM start options, warns when RAM is short), Wi-Fi pairing, screenshot and screen recording, Device Explorer (phone files and your debug app's private files: open, save, upload, delete), screen mirroring with scrcpy |
| Logcat | Level / text / regex filters, pick my app, all apps or any installed app, pause, save to file, crash finder (clickable stack traces) |
| Terminal | Alt+F12: run commands in the project folder (adb, gradlew, git...), one at a time |
| Release | Generate keystore, one-step release signing (`keystore.properties` + `.gitignore` + `build.gradle`), signed AAB/APK in one click, APK/AAB size analyzer |
| Projects | New Project wizard (Empty Views / Empty Compose Activity, built for real with Gradle in CI), Gradle Config dialog, app icon generator |
| Dependencies | Tools > Check Dependency Updates: reads `gradle/libs.versions.toml`, `group:name:version` strings in build files and the Gradle wrapper, finds newer stable versions on Google's Maven, Maven Central and the Gradle Plugin Portal, and updates the ticked ones in one click (major updates start unticked) |
| Look | Settings > Appearance: Dark or Light theme and UI scale 90-200% for HiDPI laptop screens (bigger tabs, tree, menus, buttons and editor text). Both apply as soon as you press OK, no restart. Narrow windows fold the menus into a ☰ button |
| Tool paths | File > SDK, JDK & Tool Paths: the Android SDK, JDK, adb, emulator, sdkmanager, keytool, Git and scrcpy are found automatically on Windows, Linux and macOS (environment variables, PATH, Android Studio's own JDK, the usual install folders). Each one can be picked from what was found, typed or browsed; Auto goes back to automatic. Studio Lite warns at start if the SDK or a JDK is missing |
| Updates | Once a day Studio Lite checks GitHub Releases and says when a new version is out (status bar: Download / Skip this version). Help > Check for Updates checks now; Settings turns it off |
| Low RAM | RAM meter (system + Gradle + Kotlin daemon; click to free memory), Low-RAM Gradle settings, max 12 open tabs |
| Git | Coloured file status, change markers in the editor margin (click one for the diff), side-by-side diff (also from the commit dialog), branch switch / create from the status bar, Commit (Ctrl+K), Pull (Ctrl+T), Push (Ctrl+Shift+K), history |
| Optional | Kotlin language server (Settings, off by default, ~1 GB RAM): red error underlines + smarter completion. Install [kotlin-lsp](https://github.com/Kotlin/kotlin-lsp); command `kotlin-lsp --stdio` |

Screen mirroring needs [scrcpy](https://github.com/Genymobile/scrcpy/releases). Unzip it anywhere; Studio Lite asks
for `scrcpy.exe` the first time if it can't find it.

## Build a stand-alone app

```
pip install pyinstaller
python build_exe.py
```

Share the whole `dist/StudioLite` folder (zip it), or `dist/StudioLite.app` on macOS.

## Publish a release (GitHub Actions)

On GitHub: **Actions** > **Build and Release** > **Run workflow**, type a version (e.g. `1.0.0`) and run.
It runs the tests on Windows and Linux, builds both New Project templates with real Gradle and the Android SDK,
builds Windows x64, Linux x64, macOS Apple Silicon and macOS Intel, checks each build starts, and publishes them
as release `v1.0.0` with download instructions (a failed test or template build is noted in the release notes).

The templates are also built on their own by **Build New Project templates** (`.github/workflows/templates.yml`):
when the template code changes, every Monday, or by hand. Locally: `python tests/build_templates.py`
(needs JDK 17+, `ANDROID_HOME` and internet).
The builds are not code-signed, so Windows SmartScreen and macOS Gatekeeper show a warning the first time.

## Tests

```
python tests/run_tests.py      (Windows: run_tests.bat)
```

The tests open the IDE against a throw-away project with fake `adb`, `gradlew`, `scrcpy` and a fake language server,
so no phone or SDK is needed. On Linux run them under a display (for example `xvfb-run`).

## Code layout

| File | What it does |
|---|---|
| `main.py` | Starts the app |
| `studio_lite/app.py` | Main window: tabs, background jobs, sessions, shutdown |
| `layout.py` | Top bar, menus, status bar, tool windows, Settings |
| `editor.py`, `editing.py` | Code editor and editing helpers (pairs, completion, line ops) |
| `highlight.py` | Syntax colours (one regex pass per language) |
| `project.py` | Project tree (Android/Project views), Gradle model, Gradle Config |
| `build.py` | Gradle builds, Run/Stop, keystore, icons |
| `devices.py` | adb, Device Manager, Logcat, crash finder, scrcpy |
| `search.py` | Go to File, Find in Files, Replace in Files, Rename |
| `navigation.py` | Go to Declaration, Find Usages, File Structure, Back / Forward |
| `buildfix.py`, `sdk.py`, `toolpaths.py` | Build-error fixes, SDK Manager, Gradle JDK, tool paths |
| `emulator.py` | Emulator launcher |
| `device_tools.py` | Screenshot, screen recording, Device Explorer, Terminal |
| `templates.py` | Live templates |
| `images.py` | Image tabs and the vector drawable preview |
| `deps.py` | Dependency update checker |
| `updates.py` | Update notifier (GitHub Releases) |
| `signing.py` | Release signing, build variants, signed AAB/APK |
| `apk_analyzer.py` | APK/AAB size breakdown |
| `wizard.py` | New Project templates |
| `git_tools.py` | Git status, commit, pull, push, change markers, diff, branches |
| `ram.py` | RAM meter |
| `lsp.py` | Optional language server client |
| `appearance.py` | UI scale and Dark/Light theme (live switching) |
| `tksafe.py` | Keeps Tk calls on the UI thread |
| `widgets.py`, `config.py`, `util.py` | Shared widgets, settings/colours, file and process helpers |
