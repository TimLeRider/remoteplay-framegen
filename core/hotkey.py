"""Raccourci clavier global (RegisterHotKey, sans droits admin ni dépendance)."""
import ctypes
import threading
from ctypes import wintypes

from .winutils import user32

kernel32 = ctypes.WinDLL("kernel32")
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

WM_HOTKEY, WM_QUIT, MOD_NOREPEAT = 0x0312, 0x0012, 0x4000
MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}


def parse_hotkey(spec: str):
    """'Ctrl+Alt+Space' -> (modificateurs, code VK)."""
    mods, vk = 0, None
    for tok in (t.strip().lower() for t in spec.split("+")):
        if tok in MODS:
            mods |= MODS[tok]
        elif tok == "space":
            vk = 0x20
        elif tok.startswith("f") and tok[1:].isdigit() and 1 <= int(tok[1:]) <= 24:
            vk = 0x70 + int(tok[1:]) - 1
        elif len(tok) == 1 and tok.isalnum():
            vk = ord(tok.upper())
        else:
            raise ValueError(f"Touche inconnue : {tok}")
    if vk is None:
        raise ValueError("Aucune touche principale")
    return mods, vk


class GlobalHotkey:
    def __init__(self, spec: str, callback):
        self.spec, self.callback = spec, callback
        self.ok = False
        self._tid = 0
        self._ready = threading.Event()
        self._thread = None

    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(1.0)
        return self.ok

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # crée la file de messages du thread
        try:
            mods, vk = parse_hotkey(self.spec)
            self.ok = bool(user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk))
        except ValueError:
            self.ok = False
        self._ready.set()
        if not self.ok:
            return
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.callback()
        user32.UnregisterHotKey(None, 1)

    def stop(self):
        if self._tid and self.ok:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            if self._thread:
                self._thread.join(0.5)
