"""Build a stand-alone Studio Lite app with PyInstaller (no Python needed on the target PC).

    pip install pyinstaller
    python build_exe.py

Output: dist/StudioLite/StudioLite.exe (Windows), dist/StudioLite/StudioLite (Linux) or dist/StudioLite.app (macOS).
Ship the whole dist/StudioLite folder (zip it), or the .app on macOS. A folder build starts faster and uses less RAM than
--onefile, which unpacks itself to a temp folder on every launch.
"""
import importlib.util
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def make_icon(folder):
    """Draw the app icon with Pillow (.ico for Windows, .png otherwise). Returns the path or None."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    os.makedirs(folder, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, size - 8, size - 8), radius=56, fill=(53, 116, 240, 255))
    try:
        font = ImageFont.load_default(size=170)
        d.text((size / 2, size / 2 + 4), "S", fill=(255, 255, 255, 255), font=font, anchor="mm")
    except TypeError:                                    # old Pillow: no sized default font
        d.rectangle((110, 60, 150, 180), fill=(255, 255, 255, 255))
    path = os.path.join(folder, "studio_lite.ico" if IS_WIN else "studio_lite.png")
    if IS_WIN:
        img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    else:
        img.save(path)
    return path


def main():
    if importlib.util.find_spec("PyInstaller") is None:
        sys.exit("PyInstaller is not installed. Run:  pip install pyinstaller")
    icon = make_icon(os.path.join(HERE, "build", "icon"))
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", "StudioLite",
            "--windowed", "--onedir",
            "--collect-data", "customtkinter",          # CustomTkinter's theme files
            "--exclude-module", "numpy", "--exclude-module", "pandas", "--exclude-module", "matplotlib",
            "--exclude-module", "IPython", "--exclude-module", "pytest"]
    if icon and (IS_WIN or IS_MAC):
        args += ["--icon", icon]          # macOS: PyInstaller converts the PNG to .icns with Pillow
    if IS_MAC:
        args += ["--osx-bundle-identifier", "io.github.manjeetdeswal.studiolite"]
    args.append(os.path.join(HERE, "main.py"))
    subprocess.check_call(args, cwd=HERE)
    if IS_MAC:
        exe = os.path.join(HERE, "dist", "StudioLite.app")
    else:
        exe = os.path.join(HERE, "dist", "StudioLite", "StudioLite" + (".exe" if IS_WIN else ""))
    if icon and not IS_WIN and not IS_MAC:
        shutil.copy2(icon, os.path.join(HERE, "dist", "StudioLite", "studio_lite.png"))
    print("\nDone: %s\nZip it (the whole dist/StudioLite folder on Windows/Linux) to share it." % exe)


if __name__ == "__main__":
    main()
