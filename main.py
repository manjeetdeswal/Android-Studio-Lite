"""Start Studio Lite:  python main.py"""
import importlib.util
import sys

if sys.version_info < (3, 8):
    sys.exit("Studio Lite needs Python 3.8 or newer.")
if importlib.util.find_spec("customtkinter") is None:
    sys.exit("Missing dependency. Run:  pip install -r requirements.txt")

from studio_lite.app import main  # noqa: E402

if __name__ == "__main__":
    main()
