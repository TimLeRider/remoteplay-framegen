"""Utilitaires Win32 (ctypes) : fenêtres, moniteurs, DPI, exclusion de capture."""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

HMONITOR = wintypes.HANDLE
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

OWN_TITLE = "PS Smooth"          # nos propres fenêtres (UI + rendu) sont ignorées
WDA_EXCLUDEFROMCAPTURE = 0x11    # Windows 10 2004+


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = HMONITOR
user32.GetMonitorInfoW.argtypes = [HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                       MONITORENUMPROC, wintypes.LPARAM]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def set_dpi_aware():
    """Coordonnées en pixels physiques (indispensable pour la capture)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def high_res_timer():
    """Timer système 1 ms (sleep() précis)."""
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass


def _title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _cloaked(hwnd) -> bool:
    v = wintypes.DWORD(0)
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), ctypes.sizeof(v))  # DWMWA_CLOAKED
    return v.value != 0


def list_windows():
    """Fenêtres visibles : liste de (hwnd, titre)."""
    out = []

    def cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            t = _title(hwnd)
            if t and OWN_TITLE not in t and not _cloaked(hwnd):
                out.append((hwnd, t))
        return True

    proc = WNDENUMPROC(cb)
    user32.EnumWindows(proc, 0)
    return out


def find_window(title_filter: str):
    """hwnd de la fenêtre dont le titre correspond (exact d'abord, puis « contient »)."""
    wanted = title_filter.strip().lower()
    wins = list_windows()
    for hwnd, t in wins:
        if t.lower() == wanted:
            return hwnd
    for hwnd, t in wins:
        if wanted in t.lower():
            return hwnd
    return None


def monitors():
    """Rectangles (l, t, r, b) des moniteurs, dans l'ordre d'EnumDisplayMonitors."""
    out = []

    def cb(_hm, _hdc, rc, _lp):
        r = rc.contents
        out.append((r.left, r.top, r.right, r.bottom))
        return True

    proc = MONITORENUMPROC(cb)
    user32.EnumDisplayMonitors(None, None, proc, 0)
    return out


def client_geometry(hwnd):
    """Zone cliente en coordonnées écran + moniteur. None si fenêtre réduite/invalide."""
    if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return None
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    w, h = rc.right, rc.bottom
    if w < 32 or h < 32:
        return None
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    m = (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom)
    mons = monitors()
    return {"rect": (pt.x, pt.y, pt.x + w, pt.y + h),
            "monitor": m,
            "mon_index": mons.index(m) if m in mons else 0}


def exclude_from_capture(hwnd) -> bool:
    """Rend notre fenêtre invisible pour la capture (évite la boucle de rétroaction)."""
    return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
