"""File > New Project: Empty Views Activity / Empty Compose Activity templates (Kotlin, Gradle Kotlin DSL)."""

import os
import re
import shutil
import stat
import subprocess
import tkinter as tk
import urllib.request
from tkinter import filedialog

import customtkinter as ctk

from .config import (BG_COLOR, ERROR_TEXT, IS_WIN, LOW_RAM_PROPS, NO_WINDOW, PRIMARY_COLOR, PRIMARY_HOVER,
                     SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from .util import sdk_dirs, write_text_file

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None

# One known-good, mutually compatible set (from Android Studio's late-2024 templates). Android Studio
# will offer upgrades later; change them here to start new projects on newer versions.
VERSIONS = {
    "gradle": "8.11.1", "agp": "8.7.3", "kotlin": "2.0.21", "compileSdk": 35, "targetSdk": 35,
    "coreKtx": "1.15.0", "appcompat": "1.7.0", "material": "1.12.0", "constraintlayout": "2.2.0",
    "lifecycleRuntimeKtx": "2.8.7", "activityCompose": "1.9.3", "composeBom": "2024.12.01",
    "junit": "4.13.2", "junitVersion": "1.2.1", "espressoCore": "3.6.1",
}
TEMPLATES = ("Empty Views Activity", "Empty Compose Activity")
WRAPPER_FILES = ("gradlew", "gradlew.bat", "gradle/wrapper/gradle-wrapper.jar")
WRAPPER_URL = "https://raw.githubusercontent.com/gradle/gradle/v{version}/{path}"
PACKAGE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


def suggest_package(name):
    word = re.sub(r"[^a-z0-9]", "", name.lower()) or "myapp"
    if word[0].isdigit():
        word = "app" + word
    return "com.example." + word


def theme_name(name):
    return "Theme." + ("".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", name)) or "MyApp")


def default_location(name):
    folder = re.sub(r"[^A-Za-z0-9_-]", "", name.replace(" ", "")) or "MyApplication"
    return os.path.join(os.path.expanduser("~"), "AndroidStudioProjects", folder)


def _toml(compose):
    v = VERSIONS
    lines = ["[versions]", 'agp = "%s"' % v["agp"], 'kotlin = "%s"' % v["kotlin"], 'coreKtx = "%s"' % v["coreKtx"],
             'junit = "%s"' % v["junit"], 'junitVersion = "%s"' % v["junitVersion"],
             'espressoCore = "%s"' % v["espressoCore"]]
    libs = ['androidx-core-ktx = { group = "androidx.core", name = "core-ktx", version.ref = "coreKtx" }',
            'junit = { group = "junit", name = "junit", version.ref = "junit" }',
            'androidx-junit = { group = "androidx.test.ext", name = "junit", version.ref = "junitVersion" }',
            'androidx-espresso-core = { group = "androidx.test.espresso", name = "espresso-core", '
            'version.ref = "espressoCore" }']
    plugins = ['android-application = { id = "com.android.application", version.ref = "agp" }',
               'kotlin-android = { id = "org.jetbrains.kotlin.android", version.ref = "kotlin" }']
    if compose:
        lines += ['lifecycleRuntimeKtx = "%s"' % v["lifecycleRuntimeKtx"],
                  'activityCompose = "%s"' % v["activityCompose"], 'composeBom = "%s"' % v["composeBom"]]
        libs += ['androidx-lifecycle-runtime-ktx = { group = "androidx.lifecycle", name = "lifecycle-runtime-ktx", '
                 'version.ref = "lifecycleRuntimeKtx" }',
                 'androidx-activity-compose = { group = "androidx.activity", name = "activity-compose", '
                 'version.ref = "activityCompose" }',
                 'androidx-compose-bom = { group = "androidx.compose", name = "compose-bom", version.ref = "composeBom" }',
                 'androidx-ui = { group = "androidx.compose.ui", name = "ui" }',
                 'androidx-ui-graphics = { group = "androidx.compose.ui", name = "ui-graphics" }',
                 'androidx-ui-tooling = { group = "androidx.compose.ui", name = "ui-tooling" }',
                 'androidx-ui-tooling-preview = { group = "androidx.compose.ui", name = "ui-tooling-preview" }',
                 'androidx-material3 = { group = "androidx.compose.material3", name = "material3" }']
        plugins.append('kotlin-compose = { id = "org.jetbrains.kotlin.plugin.compose", version.ref = "kotlin" }')
    else:
        lines += ['appcompat = "%s"' % v["appcompat"], 'material = "%s"' % v["material"],
                  'constraintlayout = "%s"' % v["constraintlayout"]]
        libs += ['androidx-appcompat = { group = "androidx.appcompat", name = "appcompat", version.ref = "appcompat" }',
                 'material = { group = "com.google.android.material", name = "material", version.ref = "material" }',
                 'androidx-constraintlayout = { group = "androidx.constraintlayout", name = "constraintlayout", '
                 'version.ref = "constraintlayout" }']
    return "\n".join(lines + ["", "[libraries]"] + libs + ["", "[plugins]"] + plugins) + "\n"


def project_files(name, package, min_sdk, template):
    """{relative path: text} for a new project."""
    compose = template == TEMPLATES[1]
    v = VERSIONS
    pkg_dir = "app/src/main/java/" + package.replace(".", "/")
    theme = theme_name(name)
    files = {}
    files["settings.gradle.kts"] = '''pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\\\.android.*")
                includeGroupByRegex("com\\\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "%s"
include(":app")
''' % name.replace('"', "")
    files["build.gradle.kts"] = ("// Top-level build file where you can add configuration options common to all modules.\n"
                                 "plugins {\n    alias(libs.plugins.android.application) apply false\n"
                                 "    alias(libs.plugins.kotlin.android) apply false\n" +
                                 ("    alias(libs.plugins.kotlin.compose) apply false\n" if compose else "") + "}\n")
    files["gradle.properties"] = ("# Project-wide Gradle settings.\n" +
                                  "".join("%s=%s\n" % kv for kv in LOW_RAM_PROPS.items()) +
                                  "android.useAndroidX=true\nkotlin.code.style=official\n"
                                  "android.nonTransitiveRClass=true\n")
    files["gradle/libs.versions.toml"] = _toml(compose)
    files["gradle/wrapper/gradle-wrapper.properties"] = (
        "distributionBase=GRADLE_USER_HOME\ndistributionPath=wrapper/dists\n"
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-%s-bin.zip\n"
        "networkTimeout=10000\nvalidateDistributionUrl=true\nzipStoreBase=GRADLE_USER_HOME\n"
        "zipStorePath=wrapper/dists\n" % v["gradle"])
    files[".gitignore"] = ("*.iml\n.gradle\n/local.properties\n/.idea\n.DS_Store\n/build\n/captures\n"
                           ".externalNativeBuild\n.cxx\nlocal.properties\n# Signing secrets\nkeystore.properties\n"
                           "*.jks\n*.keystore\n")
    files["app/.gitignore"] = "/build\n"
    files["app/proguard-rules.pro"] = ("# Add project specific ProGuard rules here.\n"
                                       "# More details: https://developer.android.com/build/shrink-code\n")
    plugins = "    alias(libs.plugins.android.application)\n    alias(libs.plugins.kotlin.android)\n"
    if compose:
        plugins += "    alias(libs.plugins.kotlin.compose)\n"
        deps = '''    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    debugImplementation(libs.androidx.ui.tooling)'''
    else:
        deps = '''    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.material)
    implementation(libs.androidx.constraintlayout)
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.junit)
    androidTestImplementation(libs.androidx.espresso.core)'''
    files["app/build.gradle.kts"] = '''plugins {
%s}

android {
    namespace = "%s"
    compileSdk = %d

    defaultConfig {
        applicationId = "%s"
        minSdk = %d
        targetSdk = %d
        versionCode = 1
        versionName = "1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
    kotlinOptions {
        jvmTarget = "11"
    }
%s}

dependencies {
%s
}
''' % (plugins, package, v["compileSdk"], package, int(min_sdk), v["targetSdk"],
       "    buildFeatures {\n        compose = true\n    }\n" if compose else "", deps)
    files["app/src/main/AndroidManifest.xml"] = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <application
        android:allowBackup="true"
        android:icon="@mipmap/ic_launcher"
        android:label="@string/app_name"
        android:roundIcon="@mipmap/ic_launcher_round"
        android:supportsRtl="true"
        android:theme="@style/%s">
        <activity
            android:name=".MainActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />

                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>

</manifest>
''' % theme
    files["app/src/main/res/values/strings.xml"] = ('<resources>\n    <string name="app_name">%s</string>\n'
                                                    '</resources>\n' % _xml_escape(name))
    files["app/src/main/res/values/themes.xml"] = (
        '<resources>\n    <style name="%s" parent="%s" />\n</resources>\n'
        % (theme, "android:Theme.Material.Light.NoActionBar" if compose else "Theme.Material3.DayNight.NoActionBar"))
    if compose:
        files[pkg_dir + "/MainActivity.kt"] = '''package %s

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            MaterialTheme {
                Scaffold(modifier = Modifier.fillMaxSize()) { innerPadding ->
                    Greeting(name = "Android", modifier = Modifier.padding(innerPadding))
                }
            }
        }
    }
}

@Composable
fun Greeting(name: String, modifier: Modifier = Modifier) {
    Text(text = "Hello $name!", modifier = modifier)
}

@Preview(showBackground = true)
@Composable
fun GreetingPreview() {
    MaterialTheme {
        Greeting("Android")
    }
}
''' % package
    else:
        files[pkg_dir + "/MainActivity.kt"] = '''package %s

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity

class MainActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
    }
}
''' % package
        files["app/src/main/res/layout/activity_main.xml"] = '''<?xml version="1.0" encoding="utf-8"?>
<androidx.constraintlayout.widget.ConstraintLayout xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:app="http://schemas.android.com/apk/res-auto"
    android:layout_width="match_parent"
    android:layout_height="match_parent">

    <TextView
        android:layout_width="wrap_content"
        android:layout_height="wrap_content"
        android:text="Hello World!"
        app:layout_constraintBottom_toBottomOf="parent"
        app:layout_constraintEnd_toEndOf="parent"
        app:layout_constraintStart_toStartOf="parent"
        app:layout_constraintTop_toTopOf="parent" />

</androidx.constraintlayout.widget.ConstraintLayout>
'''
    files["app/src/test/java/%s/ExampleUnitTest.kt" % package.replace(".", "/")] = '''package %s

import org.junit.Assert.assertEquals
import org.junit.Test

class ExampleUnitTest {
    @Test
    fun addition_isCorrect() {
        assertEquals(4, 2 + 2)
    }
}
''' % package
    return files


def _xml_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "\\'").replace('"', '\\"')


def _local_properties():
    for d in sdk_dirs(None):
        if os.path.isdir(os.path.join(d, "platform-tools")) or os.path.isdir(os.path.join(d, "platforms")):
            escaped = os.path.abspath(d).replace("\\", "\\\\").replace(":", "\\:")
            return "## This file must *NOT* be checked into Version Control Systems.\nsdk.dir=%s\n" % escaped
    return None


def write_icons(res_dir, letter):
    """Launcher icons for every density (Pillow), or a vector fallback."""
    sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    if Image is None:
        return False
    big = 512
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((16, 16, big - 16, big - 16), radius=110, fill=(61, 220, 132, 255))
    font = None
    try:
        font = ImageFont.load_default(size=300)
    except TypeError:          # Pillow < 10.1 has no sized default font
        font = None
    if font is not None:
        d.text((big / 2, big / 2), letter.upper(), fill=(255, 255, 255, 255), font=font, anchor="mm")
    else:
        d.ellipse((156, 156, 356, 356), fill=(255, 255, 255, 255))
    resample = getattr(Image, "Resampling", Image).LANCZOS
    for density, size in sizes.items():
        folder = os.path.join(res_dir, "mipmap-" + density)
        os.makedirs(folder, exist_ok=True)
        icon = img.resize((size, size), resample)
        icon.save(os.path.join(folder, "ic_launcher.png"))
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        rnd = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        rnd.paste(icon, (0, 0), mask)
        rnd.save(os.path.join(folder, "ic_launcher_round.png"))
    return True


VECTOR_ICON = '''<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">
    <path android:fillColor="#3DDC84" android:pathData="M0,0h108v108h-108z" />
    <path android:fillColor="#FFFFFF" android:pathData="M54,30a24,24 0,1 1,0 48a24,24 0,1 1,0 -48z" />
</vector>
'''


def create_project(dest, name, package, min_sdk, template):
    """Write all template files into dest. Returns the list of written paths."""
    written = []
    for rel, text in project_files(name, package, min_sdk, template).items():
        path = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_text_file(path, text, "utf-8", "\n")
        written.append(path)
    res = os.path.join(dest, "app", "src", "main", "res")
    if not write_icons(res, (re.findall(r"[A-Za-z]", name) or ["A"])[0]):
        manifest = os.path.join(dest, "app", "src", "main", "AndroidManifest.xml")
        os.makedirs(os.path.join(res, "drawable"), exist_ok=True)
        write_text_file(os.path.join(res, "drawable", "ic_launcher.xml"), VECTOR_ICON)
        text = open(manifest, encoding="utf-8").read().replace("@mipmap/ic_launcher_round", "@drawable/ic_launcher")
        write_text_file(manifest, text.replace("@mipmap/ic_launcher", "@drawable/ic_launcher"))
    local = _local_properties()
    if local:
        write_text_file(os.path.join(dest, "local.properties"), local)
    return written


def _make_executable(path):
    if not IS_WIN and os.path.isfile(path):
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_wrapper(dest, source_projects, emit):
    """Get gradlew + gradle-wrapper.jar: copy from another project, else download from Gradle's GitHub,
    else run an installed `gradle wrapper`. Returns True on success. Runs in a worker thread."""
    for src in source_projects:
        if src and all(os.path.isfile(os.path.join(src, *f.split("/"))) for f in WRAPPER_FILES):
            for f in WRAPPER_FILES:
                target = os.path.join(dest, *f.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(os.path.join(src, *f.split("/")), target)
            _make_executable(os.path.join(dest, "gradlew"))
            emit("Gradle wrapper copied from %s" % src, "t_ok")
            return True
    try:
        for f in WRAPPER_FILES:
            url = WRAPPER_URL.format(version=VERSIONS["gradle"], path=f)
            emit("Downloading %s" % url)
            with urllib.request.urlopen(url, timeout=30) as r:
                data = r.read()
            target = os.path.join(dest, *f.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                out.write(data)
        _make_executable(os.path.join(dest, "gradlew"))
        emit("Gradle wrapper downloaded.", "t_ok")
        return True
    except OSError as e:
        emit("Download failed: %s" % e, "t_warn")
    gradle = shutil.which("gradle")
    if gradle:
        rc = subprocess.run([gradle, "wrapper", "--gradle-version", VERSIONS["gradle"]], cwd=dest,
                            stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            creationflags=NO_WINDOW if IS_WIN else 0).returncode
        if rc == 0:
            emit("Gradle wrapper created with your installed Gradle.", "t_ok")
            return True
    emit("Could not get the Gradle wrapper. Copy gradlew, gradlew.bat and gradle/wrapper/gradle-wrapper.jar "
         "from any Android project into this one.", "t_error")
    return False


class WizardMixin:
    def new_project_dialog(self):
        win = self._dialog("New Project", 560, 430)
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=20, pady=16)
        frame.grid_columnconfigure(1, weight=1)
        tk.Label(frame, text="New Project", bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(13, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        template_var = ctk.StringVar(value=TEMPLATES[0])
        name_e, pkg_e, loc_e = (ctk.CTkEntry(frame, height=28, corner_radius=4, fg_color=SURFACE_COLOR,
                                             border_width=1, border_color=SURFACE_ELEVATED) for _ in range(3))
        min_var = ctk.StringVar(value="24")
        rows = [("Template", ctk.CTkOptionMenu(frame, values=list(TEMPLATES), variable=template_var,
                                               fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                                               text_color=TEXT_PRIMARY)),
                ("Name", name_e), ("Package name", pkg_e), ("Save location", loc_e),
                ("Minimum SDK", ctk.CTkOptionMenu(frame, values=[str(n) for n in range(21, 31)], variable=min_var,
                                                  fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                                                  text_color=TEXT_PRIMARY))]
        for i, (label, w) in enumerate(rows, start=1):
            tk.Label(frame, text=label, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(
                row=i, column=0, sticky="w", pady=5)
            w.grid(row=i, column=1, sticky="ew", pady=5, padx=(12, 0))
        tk.Label(frame, text="API 24 (Android 7.0) runs on nearly all phones in use. Kotlin + Gradle Kotlin DSL, AGP %s."
                 % VERSIONS["agp"],
                 bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), wraplength=340, justify="left").grid(
            row=6, column=1, sticky="w", padx=(12, 0))
        name_e.insert(0, "My Application")
        state = {"pkg_auto": True, "loc_auto": True}

        def sync(event=None):
            name = name_e.get().strip() or "My Application"
            if state["pkg_auto"]:
                pkg_e.delete(0, "end")
                pkg_e.insert(0, suggest_package(name))
            if state["loc_auto"]:
                loc_e.delete(0, "end")
                loc_e.insert(0, default_location(name))
        name_e.bind("<KeyRelease>", sync)
        pkg_e.bind("<Key>", lambda e: state.update(pkg_auto=False))
        loc_e.bind("<Key>", lambda e: state.update(loc_auto=False))
        sync()

        def browse():
            p = filedialog.askdirectory(parent=win, title="Parent folder for the project")
            if p:
                state["loc_auto"] = False
                loc_e.delete(0, "end")
                loc_e.insert(0, os.path.join(p, os.path.basename(default_location(name_e.get()))))
        ctk.CTkButton(frame, text="...", width=32, fg_color=SURFACE_ELEVATED, command=browse,
                      text_color=TEXT_PRIMARY).grid(row=4, column=2,
                                                                                                   padx=(4, 0))
        error = tk.Label(frame, text="", bg=BG_COLOR, fg=ERROR_TEXT, font=self.uf(9), wraplength=480, justify="left")
        error.grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 0))

        def create():
            name, pkg, dest = name_e.get().strip(), pkg_e.get().strip(), os.path.abspath(loc_e.get().strip())
            if not name:
                error.configure(text="Enter an app name.")
                return
            if not PACKAGE_RE.match(pkg):
                error.configure(text="Package name must look like com.example.myapp (lowercase, at least one dot).")
                return
            if os.path.exists(dest) and os.listdir(dest):
                error.configure(text="That folder already exists and is not empty.")
                return
            try:
                create_project(dest, name, pkg, int(min_var.get()), template_var.get())
            except OSError as e:
                error.configure(text="Could not create the project: %s" % e)
                return
            win.destroy()
            self.load_project(dest)
            sources = [self.settings.get("last_project")] + list(self.settings.get("recent_projects", []))
            sources = [s for s in sources if s and os.path.isdir(s) and norm(s) != norm(dest)]
            self.show_tool("build")

            def job():
                if install_wrapper(dest, sources, self.emit):
                    self.emit("Project created. Press Make (Ctrl+F9) - the first build downloads Gradle and "
                              "Android libraries, which takes a few minutes.", "t_ok")
                self.call_ui(self.refresh_tree)
            self._start_job("new-project", job)
        ctk.CTkButton(win, text="Create", width=110, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=create).pack(side="right", padx=20, pady=(0, 16))
        self._wizard_ui = (win, template_var, name_e, pkg_e, loc_e, min_var, create)     # used by tests


def norm(p):
    return os.path.normcase(os.path.abspath(p))
