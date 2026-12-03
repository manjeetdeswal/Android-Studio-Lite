"""Tk is not thread-safe, but Python's garbage collector runs in whatever thread happens to be allocating.
When a background thread (a build, adb, the symbol index...) frees a Tk font, variable or image, the object's
__del__ calls Tk from that thread, which can deadlock Tk at random (seen as a hang inside drawing code).

install() makes those finalizers safe: off the main thread they only queue the cleanup, and flush() - called
regularly by the UI loop - runs it on the main thread.
"""

import collections
import threading
import tkinter
import tkinter.font

_pending = collections.deque()
_installed = False


def _guard(cls):
    original = cls.__dict__.get("__del__")
    if original is None or getattr(original, "_tksafe", False):
        return

    def __del__(self):
        if threading.current_thread() is threading.main_thread():
            original(self)
        else:
            # keeping a reference here resurrects the object until the main thread finalizes it
            _pending.append(lambda: original(self))
    __del__._tksafe = True
    cls.__del__ = __del__


def install():
    global _installed
    if _installed:
        return
    _installed = True
    for cls in (tkinter.font.Font, tkinter.Variable, tkinter.Image):
        _guard(cls)
    try:
        from PIL import ImageTk
        _guard(ImageTk.PhotoImage)
        _guard(ImageTk.BitmapImage)
    except ImportError:
        pass


def flush():
    """Run the queued Tk cleanups. Call on the main thread only."""
    while _pending:
        try:
            _pending.popleft()()
        except Exception:     # noqa: BLE001 - the Tk object may already be gone with its window
            pass


def pending_count():
    return len(_pending)
