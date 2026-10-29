"""SourceLoop desktop widget: the checker in a small always-on-top window over any app.

Run with .venv/bin/python widget.py (install requirements-widget.txt first). It reuses a server
already running on HOST:PORT, otherwise starts one in-process. Press the hotkey to show/hide.
"""
from __future__ import annotations

import os
import sys
import threading
import time

import httpx
import uvicorn
import webview

import capture
from app import app

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
BASE = f"http://{HOST}:{PORT}"
HOTKEY = os.getenv("WIDGET_HOTKEY", "ctrl+alt+s").lower()
COMPACT, EXPANDED = (440, 780), (1180, 860)

# macOS virtual key codes (kVK_ANSI_*) and Carbon modifier flags.
MAC_KEYS = dict(zip("asdfhgzxcv", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9])) | dict(zip("bqweryt", [11, 12, 13, 14, 15, 16, 17])) \
    | dict(zip("123465", [18, 19, 20, 21, 22, 23])) | {"9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34,
                                                         "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46, "space": 49}
MAC_MODS = {"cmd": 256, "shift": 512, "alt": 2048, "ctrl": 4096}
MAC_SYMBOLS = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}
_keep = []  # ctypes callbacks and refs that must outlive registration


def hotkey_label() -> str:
    *mods, key = HOTKEY.split("+")
    if sys.platform == "darwin":
        return "".join(MAC_SYMBOLS.get(m, m) for m in mods) + key.upper()
    return "+".join([m.capitalize() for m in mods] + [key.upper()])


def register_mac_hotkey(callback) -> bool:
    """Carbon RegisterEventHotKey: a true global hotkey that needs no Accessibility permission. Main thread only."""
    import ctypes
    import ctypes.util
    *mods, key = HOTKEY.split("+")
    if key not in MAC_KEYS or any(m not in MAC_MODS for m in mods):
        return False
    carbon = ctypes.CDLL(ctypes.util.find_library("Carbon"))

    class EventTypeSpec(ctypes.Structure):
        _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

    class EventHotKeyID(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    handler_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
    carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, handler_type, ctypes.c_ulong, ctypes.POINTER(EventTypeSpec),
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p,
                                           ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    fourcc = lambda s: int.from_bytes(s.encode(), "big")  # noqa: E731

    def on_hotkey(_call, _event, _data):
        threading.Thread(target=callback, daemon=True).start()  # never block the Cocoa main loop
        return 0

    handler = handler_type(on_hotkey)
    target = carbon.GetApplicationEventTarget()
    handler_ref, hotkey_ref = ctypes.c_void_p(), ctypes.c_void_p()
    spec = EventTypeSpec(fourcc("keyb"), 5)  # kEventClassKeyboard, kEventHotKeyPressed
    if carbon.InstallEventHandler(target, handler, 1, ctypes.byref(spec), None, ctypes.byref(handler_ref)) != 0:
        return False
    status = carbon.RegisterEventHotKey(MAC_KEYS[key], sum(MAC_MODS[m] for m in mods), EventHotKeyID(fourcc("SrcL"), 1),
                                        target, 0, ctypes.byref(hotkey_ref))
    _keep.extend([handler, handler_ref, hotkey_ref, carbon])
    return status == 0


def register_pynput_hotkey(callback) -> bool:
    try:
        from pynput import keyboard
    except ImportError:
        return False
    *mods, key = HOTKEY.split("+")
    listener = keyboard.GlobalHotKeys({"+".join(f"<{m}>" for m in mods) + "+" + key: callback})
    listener.daemon = True
    listener.start()
    _keep.append(listener)
    return True


class WidgetAPI:
    """Exposed to the page as window.pywebview.api. Private attributes stay hidden from JavaScript."""

    def __init__(self):
        self._window = None
        self._clipboard = capture.Clipboard()
        self._seen = None
        self._visible = True
        self._hotkey = False

    def status(self) -> dict:
        return {"hotkey": hotkey_label() if self._hotkey else "", "ocr": capture.ocr_available(),
                "pinned": self._window.on_top, "platform": sys.platform}

    def read_clipboard(self, only_new: bool = False):
        marker = self._clipboard.marker()
        if only_new and marker == self._seen:
            return None
        self._seen = marker
        return capture.clipboard_payload(*self._clipboard.read())

    def capture_screen(self) -> dict:
        try:
            return capture.capture_region(self._hide, self._show)
        except Exception:
            self._show()
            return {"error": "Screen capture failed. Try again, or copy the answer instead."}

    def set_pinned(self, pinned: bool) -> bool:
        self._window.on_top = bool(pinned)
        return bool(pinned)

    def set_expanded(self, expanded: bool) -> bool:
        width, height = EXPANDED if expanded else COMPACT
        screen = webview.screens[0]
        height = min(height, screen.height - 80)
        self._window.resize(width, height)
        self._window.move(max(0, screen.width - width - 24), 40)
        return bool(expanded)

    def hide(self) -> None:
        self._hide()

    def _hide(self):
        self._visible = False
        self._window.hide()

    def _show(self):
        self._visible = True
        self._window.show()

    def _toggle(self):
        active = True
        if sys.platform == "darwin":
            from AppKit import NSApplication
            active = NSApplication.sharedApplication().isActive()
        if self._visible and active:
            self._hide()
            return
        self._show()
        time.sleep(0.15)
        self._window.run_js("window.sourceloopShown && window.sourceloopShown()")


def server_running() -> bool:
    try:
        return httpx.get(BASE + "/api/config", timeout=1, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def start_server() -> None:
    if server_running():
        return
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return
        time.sleep(0.05)
    sys.exit(f"Could not start the SourceLoop server on {BASE}. Is another program using port {PORT}?")


def setup(api: WidgetAPI) -> None:
    """Runs after the GUI loop starts: register the hotkey and float over full-screen apps."""
    if sys.platform != "darwin":
        api._hotkey = register_pynput_hotkey(api._toggle)
        return
    from AppKit import NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary
    from PyObjCTools import AppHelper

    def on_main():
        api._hotkey = register_mac_hotkey(api._toggle)
        if api._window.native:
            api._window.native.setCollectionBehavior_(
                NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary)

    AppHelper.callAfter(on_main)


def main() -> None:
    start_server()
    api = WidgetAPI()
    screen = webview.screens[0]
    width, height = COMPACT[0], min(COMPACT[1], screen.height - 80)
    api._window = webview.create_window("SourceLoop", BASE + "/?widget=1", js_api=api, width=width, height=height,
                                        x=max(0, screen.width - width - 24), y=40, min_size=(360, 480),
                                        on_top=True, text_select=True)
    print(f"SourceLoop widget running on {BASE}. Press {hotkey_label()} to show or hide it; close the window to quit.")
    webview.start(setup, api)


if __name__ == "__main__":
    main()
