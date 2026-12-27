# -*- coding: utf-8 -*-
"""Desktop window launcher for 恋爱日志.

The app's UI is a local web app served on 127.0.0.1.  It is presented inside the
system Chromium browser (Microsoft Edge first, then Google Chrome) using
``--app=<url>``, which opens a chromeless application window.

Two hosting modes are used, best first:

1. **Frameless host window** (default).  We create our own borderless Win32
   window (no title bar, no window buttons, taskbar icon + title from the app)
   and re-parent the Chromium app window into it as a child, shifted so that
   only the page content is visible.  The invisible Chromium frame (title bar
   and resize borders) is measured from the page viewport window at start-up,
   so the page lines up pixel-exactly with the host.  Dragging the header area
   moves the window, dragging near an edge resizes it (polled, because the page
   covers the whole client area).  On every activation a harmless synthetic
   click is posted to the page so that Chromium routes keystrokes to the page
   right away (typing the password works without clicking first).  This is
   what makes the app look and feel like a real borderless desktop app.

2. **Windowed Chromium app window** (fallback).  Used if the host window could
   not be created; the window keeps Chromium's title bar.

Session lifetime is tracked by watching the *window* (host window, or a window
whose title starts with the app name / contains our host:port) rather than only
the browser process we spawned: Edge/Chrome may hand a launch off to an already
running browser process and exit immediately, in which case the window lives on
in that other process.  Keeping the local server alive as long as our window
exists makes the app robust against such hand-offs and browser restarts.

If neither browser is available we fall back to the bundled ``pywebview``
(WebView2) window, and as a last resort to the system default browser.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import webbrowser
from ctypes import wintypes as wt
from pathlib import Path

from store import APP_TITLE, VERSION

MUTEX_NAME = "Local\\OurLittleUniverse_Singleton_v1"
CREATE_NO_WINDOW = 0x08000000

_EDGE_CANDIDATES = [
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
]
_CHROME_CANDIDATES = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
]

_MUTEX_HANDLE = None

# ── Win32 constants ──────────────────────────────────────────
_LRESULT = ctypes.c_longlong
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

_WS_POPUP = 0x80000000
_WS_VISIBLE = 0x10000000
_WS_CHILD = 0x40000000
_WS_CLIPCHILDREN = 0x02000000
_WS_CLIPSIBLINGS = 0x04000000
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_TOOLWINDOW = 0x00000080

_WM_SIZE = 0x0005
_WM_ACTIVATE = 0x0006
_WM_SETFOCUS = 0x0007
_WM_CLOSE = 0x0010
_WM_DESTROY = 0x0002
_WM_TIMER = 0x0113
_WM_SETICON = 0x0080

_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_SW_HIDE = 0
_SW_SHOW = 5
_SW_MINIMIZE = 6
_SW_RESTORE = 9
# DWM rounded corners (Windows 11): DWMWA_WINDOW_CORNER_PREFERENCE
_DWMWA_CORNER_PREFERENCE = 33
_DWMWCP_DONOTROUND = 1
_DWMWCP_ROUND = 2
# radius of the GDI region fallback (older Windows), in DIPs
_CORNER_RADIUS_DIP = 14
_SM_CXICON = 11
_SM_CXSMICON = 49
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_VK_LBUTTON = 0x01

_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_MK_LBUTTON = 0x0001

# geometry of Chromium's own frame that gets clipped away (DIPs, used as the
# fallback before the real offsets have been measured from the page viewport)
_CHROMIUM_TITLE_DIP = 30
_CHROMIUM_BORDER_DIP = 7
# Where the harmless "focus priming" click lands, in CSS px: the decorative
# logo at the top of the navigation rail (it has no click handler), or the
# lock-screen backdrop before the app shell is shown.
_PRIME_X = 44
_PRIME_Y = 40
# drag zone inside the page header (CSS px): between the nav rail and the search box
_DRAG_X0 = 104
_DRAG_X1_RATIO = 0.55
_DRAG_Y0 = 4
_DRAG_Y1 = 92
# slim empty band at the top of the page (CSS px) that carries the window
# controls on the right and doubles as a drag handle
_BAND_H = 42
_BAND_RIGHT_RESERVE = 128


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_HOST = {
    "hwnd": None, "child": None, "proc": None, "cls": None, "proc_ref": None,
    "frame": None,  # (left, top, right, bottom) invisible Chromium frame, measured
    "border": 11, "title_h": 45, "scale": 1.5, "min_w": 1180, "min_h": 760,
    "drag": None, "resize": None, "prev_down": False, "debug": False,
    "work": (0, 0, 1440, 900), "brush": None, "icon": "",
    "prime": 0, "prime_next": 0.0, "frame_deadline": 0.0, "clip_l": 2, "clip_r": 4,
    "maximized": False, "restore_rect": None, "round_mode": "", "maxpress": None,
}


def _win32():
    """Return user32 with argtypes/restype configured (once)."""
    u = ctypes.windll.user32
    if getattr(_win32, "_ready", False):
        return u
    _set_dpi_aware()
    u.DefWindowProcW.restype = _LRESULT
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.CreateWindowExW.restype = wt.HWND
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.RegisterClassExW.argtypes = [ctypes.c_void_p]
    u.LoadCursorW.restype = wt.HANDLE
    u.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    u.LoadImageW.restype = wt.HANDLE
    u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    u.SendMessageW.restype = _LRESULT
    u.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.DestroyWindow.argtypes = [wt.HWND]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u.SetFocus.argtypes = [wt.HWND]
    u.SetParent.argtypes = [wt.HWND, wt.HWND]
    u.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
    u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.GetWindowLongPtrW.restype = ctypes.c_longlong
    u.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    u.SetWindowLongPtrW.restype = ctypes.c_longlong
    u.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_longlong]
    u.GetWindowTextLengthW.argtypes = [wt.HWND]
    u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [wt.HWND]
    u.IsWindow.argtypes = [wt.HWND]
    u.IsIconic.argtypes = [wt.HWND]
    u.SetForegroundWindow.argtypes = [wt.HWND]
    u.GetForegroundWindow.restype = wt.HWND
    u.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    u.GetAsyncKeyState.restype = ctypes.c_short
    u.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    u.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    u.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.c_void_p]
    u.GetWindowThreadProcessId.restype = wt.DWORD
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
    u.EnumChildWindows.argtypes = [wt.HWND, ctypes.c_void_p, wt.LPARAM]
    u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.SetWindowRgn.argtypes = [wt.HWND, wt.HANDLE, wt.BOOL]
    k32 = ctypes.windll.kernel32
    k32.GetModuleHandleW.restype = wt.HMODULE
    k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k32.GetCurrentThreadId.restype = wt.DWORD
    gdi32 = ctypes.windll.gdi32
    gdi32.CreateSolidBrush.restype = wt.HBRUSH
    gdi32.CreateSolidBrush.argtypes = [wt.DWORD]
    gdi32.CreateRoundRectRgn.restype = wt.HANDLE
    gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    except Exception:
        pass
    _win32._ready = True
    return u


# ── browser / geometry helpers ───────────────────────────────
def _expand(p: str) -> str:
    return os.path.expandvars(p)


def _registry_app_path(exe_name: str) -> str | None:
    """Look up ``HKLM/HKCU\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths``."""
    try:
        import winreg
    except Exception:
        return None
    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, sub, 0, winreg.KEY_READ | flag) as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    val = str(val).strip().strip('"')
                    if val and Path(val).is_file():
                        return val
            except OSError:
                continue
    return None


def find_browsers() -> list[tuple[str, str]]:
    """Return ``[(kind, exe_path), ...]`` ordered by preference."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(kind: str, path: str | None):
        if not path:
            return
        p = Path(path)
        key = str(p).lower()
        if key in seen or not p.is_file():
            return
        seen.add(key)
        found.append((kind, str(p)))

    for pat in _EDGE_CANDIDATES:
        add("edge", _expand(pat))
    add("edge", _registry_app_path("msedge.exe"))
    for pat in _CHROME_CANDIDATES:
        add("chrome", _expand(pat))
    add("chrome", _registry_app_path("chrome.exe"))
    return found


def _set_dpi_aware() -> None:
    """Make this process DPI aware so window geometry is computed in real pixels."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _dpi_scale() -> float:
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    try:
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def work_area() -> tuple[int, int, int, int]:
    """Primary monitor work area (physical px) as ``(left, top, width, height)``."""
    try:
        user32 = ctypes.windll.user32

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rc = RECT()
        # SPI_GETWORKAREA = 0x0030
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
            return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
    except Exception:
        pass
    return 0, 0, 1440, 900


def compute_window_rect() -> tuple[int, int, int, int]:
    """Centered app window in DIPs (what Chromium's --window-size/--window-position expect).

    The work area is measured in physical pixels (process is DPI aware) and then
    converted back to DIPs so the browser applies the display scale itself.
    """
    _set_dpi_aware()
    scale = _dpi_scale()
    left, top, ww, wh = work_area()
    logical_w, logical_h = ww / scale, wh / scale
    lw = min(1400, max(1024, int(logical_w) - 80))
    lw = min(lw, int(logical_w))
    lh = min(880, max(700, int(logical_h) - 80))
    lh = min(lh, int(logical_h))
    x = int(left / scale) + max(0, (int(logical_w) - lw) // 2)
    y = int(top / scale) + max(0, (int(logical_h) - lh) // 2)
    return x, y, lw, lh


def acquire_single_instance() -> bool:
    """True if we are the first instance; False if one is already running."""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        handle = kernel32.CreateMutexW(None, 0, MUTEX_NAME)
        if not handle:
            return True
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        # keep the handle alive for the lifetime of the process
        global _MUTEX_HANDLE
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def find_app_windows(port_str: str = "") -> list[int]:
    """Visible top-level windows that belong to our app (by title)."""
    found: list[int] = []
    try:
        u = _win32()

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            try:
                if not u.IsWindowVisible(hwnd):
                    return True
                n = u.GetWindowTextLengthW(hwnd)
                if n <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value
                if title.startswith(APP_TITLE) or (port_str and port_str in title):
                    found.append(int(hwnd))
            except Exception:
                pass
            return True

        u.EnumWindows(_cb, 0)
    except Exception:
        pass
    return found


def focus_existing_window() -> bool:
    """Bring an already-open 恋爱日志 window to the foreground."""
    try:
        wins = find_app_windows()
        if not wins:
            return False
        u = _win32()
        hwnd = wins[0]
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            u.ShowWindow(hwnd, 5)  # SW_SHOW
        u.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def request_quit() -> bool:
    """Close the app window (used by 设置 → 退出软件)."""
    try:
        u = _win32()
        host = _HOST.get("hwnd")
        if host:
            u.PostMessageW(host, _WM_CLOSE, 0, 0)
            return True
        wins = find_app_windows()
        if wins:
            u.PostMessageW(wins[0], _WM_CLOSE, 0, 0)
            return True
    except Exception:
        pass
    return False


def window_action(action: str) -> dict:
    """Window controls driven by the page (minimize / maximize / close).

    Returns ``{"ok": bool, "managed": bool, "maximized": bool}``; ``managed``
    is False when the page is not hosted in our frameless window (e.g. opened
    in a normal browser tab), in which case the page hides its window buttons.
    """
    try:
        u = _win32()
        host = _HOST.get("hwnd")
        if not host or not u.IsWindow(host):
            return {"ok": False, "managed": False, "maximized": False}
        if action == "info":
            return {"ok": True, "managed": True, "maximized": bool(_HOST.get("maximized"))}
        if action == "show":
            u.ShowWindow(host, 9)  # SW_RESTORE
            u.SetForegroundWindow(host)
        elif action == "min":
            u.ShowWindow(host, _SW_MINIMIZE)
        elif action == "max":
            if _HOST.get("maximized"):
                _restore_window()
            else:
                _maximize_window()
        elif action == "restore":
            _restore_window()
        elif action == "close":
            u.PostMessageW(host, _WM_CLOSE, 0, 0)
        else:
            return {"ok": False, "managed": True, "maximized": bool(_HOST.get("maximized")),
                    "error": "未知的窗口操作"}
        return {"ok": True, "managed": True, "maximized": bool(_HOST.get("maximized"))}
    except Exception as exc:
        return {"ok": False, "managed": bool(_HOST.get("hwnd")),
                "maximized": bool(_HOST.get("maximized")), "error": str(exc)}


def browser_args(url: str, profile_dir: Path, rect: tuple[int, int, int, int]) -> list[str]:
    x, y, w, h = rect
    profile_dir.mkdir(parents=True, exist_ok=True)
    return [
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        f"--window-size={w},{h}",
        f"--window-position={x},{y}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-service-autorun",
        "--disable-background-mode",
        "--disable-extensions",
        "--disable-sync",
        "--hide-crash-restore-bubble",
        "--lang=zh-CN",
        "--disable-features=msEdgeFirstRunExperience,msEdgeStartupBoost,Translate",
    ]


# ── frameless host window ────────────────────────────────────
def _find_render_widget(child: int) -> int | None:
    """The Chromium window that actually hosts the page viewport."""
    u = _win32()
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lp):
        try:
            buf = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(hwnd, buf, 64)
            if buf.value == "Chrome_RenderWidgetHostHWND":
                found.append(int(hwnd))
                return False
        except Exception:
            pass
        return True

    try:
        u.EnumChildWindows(child, ctypes.cast(_cb, ctypes.c_void_p), 0)
    except Exception:
        return None
    return found[0] if found else None


def _measure_frame() -> bool:
    """Measure Chromium's invisible frame (left, top, right, bottom) in real px.

    The page viewport is the render-widget window; its offset from the browser
    window's outer rectangle is exactly the title bar / resize border that has
    to be clipped away.  Measuring it keeps the page pixel-aligned with the
    host window across Edge/Chrome versions and display scales.
    """
    u = _win32()
    child = _HOST.get("child")
    if not child or not u.IsWindow(child):
        return False
    render = _find_render_widget(child)
    if not render:
        return False
    cr, rr = wt.RECT(), wt.RECT()
    u.GetWindowRect(child, ctypes.byref(cr))
    u.GetWindowRect(render, ctypes.byref(rr))
    left, top = rr.left - cr.left, rr.top - cr.top
    right, bottom = cr.right - rr.right, cr.bottom - rr.bottom
    limit = int(round(160 * _HOST["scale"]))
    if any(v < 0 or v > limit for v in (left, top, right, bottom)):
        return False
    if rr.right - rr.left < 50 or rr.bottom - rr.top < 50:
        return False
    _HOST["frame"] = (left, top, right, bottom)
    _HOST["border"], _HOST["title_h"] = left, top
    return True


def _frame() -> tuple[int, int, int, int]:
    f = _HOST.get("frame")
    if f:
        return f
    b = _HOST["border"]
    return b, _HOST["title_h"], b, b


def _apply_corners(round_on: bool) -> None:
    """Round (or square, when maximized) the four corners of the host window."""
    u = _win32()
    host = _HOST.get("hwnd")
    if not host or not u.IsWindow(host):
        return
    mode = _HOST.get("round_mode")
    if mode == "dwm":
        try:
            dwm = ctypes.windll.dwmapi
            val = ctypes.c_int(_DWMWCP_ROUND if round_on else _DWMWCP_DONOTROUND)
            if dwm.DwmSetWindowAttribute(host, _DWMWA_CORNER_PREFERENCE,
                                         ctypes.byref(val), ctypes.sizeof(val)) == 0:
                return
        except Exception:
            pass
    if mode != "region":
        return
    try:
        if not round_on:
            u.SetWindowRgn(host, None, True)
            return
        rc = wt.RECT()
        u.GetWindowRect(host, ctypes.byref(rc))
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w <= 0 or h <= 0:
            return
        r = max(4, int(round(_CORNER_RADIUS_DIP * _HOST["scale"])))
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, r, r)
        if rgn:
            u.SetWindowRgn(host, rgn, True)
    except Exception:
        pass


def _enable_rounding(host: int) -> None:
    """Prefer DWM rounded corners (Windows 11); fall back to a round window region."""
    mode = ""
    try:
        dwm = ctypes.windll.dwmapi
        val = ctypes.c_int(_DWMWCP_ROUND)
        if dwm.DwmSetWindowAttribute(host, _DWMWA_CORNER_PREFERENCE,
                                     ctypes.byref(val), ctypes.sizeof(val)) == 0:
            mode = "dwm"
    except Exception:
        pass
    _HOST["round_mode"] = mode or "region"
    _apply_corners(True)


def _maximize_window() -> None:
    """Fill the monitor work area; corners become square while maximized."""
    u = _win32()
    host = _HOST.get("hwnd")
    if not host or _HOST.get("maximized"):
        return
    rc = wt.RECT()
    u.GetWindowRect(host, ctypes.byref(rc))
    _HOST["restore_rect"] = (rc.left, rc.top, rc.right, rc.bottom)
    _HOST["maximized"] = True
    left, top, ww, wh = work_area()
    u.SetWindowPos(host, 0, left, top, ww, wh, _SWP_NOZORDER | _SWP_NOACTIVATE)
    _apply_corners(False)


def _restore_window() -> None:
    """Return from the maximized state to the remembered floating rectangle."""
    u = _win32()
    host = _HOST.get("hwnd")
    if not host or not _HOST.get("maximized"):
        return
    r = _HOST.get("restore_rect")
    _HOST["maximized"] = False
    _HOST["restore_rect"] = None
    if r:
        left, top, ww, wh = _HOST["work"]
        l, t, rr, bb = r
        w = max(_HOST["min_w"], min(rr - l, ww))
        h = max(_HOST["min_h"], min(bb - t, wh))
        l = max(left, min(left + ww - w, l))
        t = max(top, min(top + wh - h, t))
        u.SetWindowPos(host, 0, l, t, w, h, _SWP_NOZORDER | _SWP_NOACTIVATE)
    _apply_corners(True)


def _layout_child() -> None:
    """Size and place the browser window so the page fills the host exactly.

    The page is laid out a few pixels wider than the host and shifted left by
    ``clip_l``: Chromium paints a 1px window-edge line along the rightmost
    column of its viewport, which is clipped away this way.
    """
    u = _win32()
    host, child = _HOST.get("hwnd"), _HOST.get("child")
    if not host or not child or not u.IsWindow(child):
        return
    rc = wt.RECT()
    u.GetClientRect(host, ctypes.byref(rc))
    w, h = rc.right, rc.bottom
    left, top, right, bottom = _frame()
    clip_l, clip_r = _HOST["clip_l"], _HOST["clip_r"]
    u.MoveWindow(child, -clip_l - left, -top, left + w + clip_l + clip_r + right, h + top + bottom, True)


def _focus_child() -> None:
    u = _win32()
    child = _HOST.get("child")
    host = _HOST.get("hwnd")
    if not child:
        return
    try:
        k32 = ctypes.windll.kernel32
        tid_self = k32.GetCurrentThreadId()
        render = _find_render_widget(child)
        targets = [child] + ([render] if render else [])
        attached = []
        for t in targets:
            tid_t = u.GetWindowThreadProcessId(t, None)
            if tid_t and tid_t != tid_self and tid_t not in attached:
                u.AttachThreadInput(tid_self, tid_t, True)
                attached.append(tid_t)
        try:
            if host:
                u.SetForegroundWindow(host)
            u.SetFocus(child)
            if render:
                u.SetFocus(render)
        finally:
            for tid_t in attached:
                u.AttachThreadInput(tid_self, tid_t, False)
    except Exception:
        pass


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("flags", wt.DWORD),
        ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND), ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    ]


def _page_has_focus() -> bool:
    """True when the browser's render widget already owns keyboard focus.

    Real clicks inside the page make Chromium take focus and Windows then sends
    WM_ACTIVATE to our host; in that case no synthetic priming click is needed
    (and it would land on whatever overlay is open, e.g. a modal backdrop).
    """
    u = _win32()
    child = _HOST.get("child")
    if not child or not u.IsWindow(child):
        return False
    render = _find_render_widget(child)
    if not render:
        return False
    try:
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        fg = u.GetForegroundWindow()
        tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
        if not tid or not u.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return False
        f = gti.hwndFocus
        if not f:
            return False
        # Windows keeps keyboard focus on the embedded Chrome_WidgetWin_1; the
        # render widget inside it is what Chromium routes keys to once clicked.
        return f == child or f == render or bool(u.IsChild(render, f))
    except Exception:
        return False


def _arm_focus() -> None:
    """Schedule harmless clicks that hand keyboard focus to the page."""
    _HOST["prime"] = 2
    _HOST["prime_next"] = time.time() + 0.3
    if _HOST.get("debug"):
        print(f"[launcher] arm_focus prime_next={_HOST['prime_next']:.3f}", flush=True)


def _prime_focus() -> bool:
    """Make Chromium route keystrokes to the page without a real click.

    After re-parenting, Windows focuses the browser's top-level widget, which
    does not forward keys to the page until its render widget has been clicked
    once.  Posting a click to the page's invisible #prime-sink layer at CSS
    (44,40) reproduces that first click without moving the real cursor; the sink
    swallows it so it can never hit a modal backdrop or blur a form field.
    """
    u = _win32()
    child = _HOST.get("child")
    if not child or not u.IsWindow(child):
        return False
    render = _find_render_widget(child)
    if not render:
        return False
    s = _HOST["scale"]
    x, y = int(round(_PRIME_X * s)), int(round(_PRIME_Y * s))
    lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
    u.PostMessageW(render, _WM_MOUSEMOVE, 0, lp)
    u.PostMessageW(render, _WM_LBUTTONDOWN, _MK_LBUTTON, lp)
    u.PostMessageW(render, _WM_LBUTTONUP, 0, lp)
    if _HOST.get("debug"):
        print(f"[launcher] prime_focus click at ({x},{y}) t={time.time():.3f}", flush=True)
    return True


def _tick() -> None:
    u = _win32()
    host = _HOST.get("hwnd")
    if not host:
        return
    child = _HOST.get("child")
    if child and not u.IsWindow(child):
        # the page window disappeared on its own (Ctrl+W, browser crash...) → close host too
        u.PostMessageW(host, _WM_CLOSE, 0, 0)
        return
    now = time.time()
    if _HOST.get("frame") is None and now < _HOST.get("frame_deadline", 0.0):
        if _measure_frame():
            _layout_child()
    if _HOST["prime"] > 0 and now >= _HOST["prime_next"]:
        if _prime_focus():
            _HOST["prime"] -= 1
            _HOST["prime_next"] = now + 0.8
        else:
            _HOST["prime_next"] = now + 0.15
    pt = _POINT()
    u.GetCursorPos(ctypes.byref(pt))
    down = bool(u.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)
    pressed = down and not _HOST["prev_down"]
    released = (not down) and _HOST["prev_down"]
    _HOST["prev_down"] = down

    rc = wt.RECT()
    u.GetWindowRect(host, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    s = _HOST["scale"]

    if pressed and not _HOST["drag"] and not _HOST["resize"]:
        # resize when pressing within 5px of an edge (not while maximized)
        edge = 0
        if not _HOST.get("maximized"):
            if abs(pt.x - rc.left) <= 5:
                edge |= 1
            if abs(pt.x - rc.right) <= 5:
                edge |= 2
            if abs(pt.y - rc.top) <= 5:
                edge |= 4
            if abs(pt.y - rc.bottom) <= 5:
                edge |= 8
        if edge:
            _HOST["resize"] = {"edge": edge, "sx": pt.x, "sy": pt.y, "rect": (rc.left, rc.top, rc.right, rc.bottom)}
            return
        # drag when pressing in the top window band or the page header's title area
        rx, ry = pt.x - rc.left, pt.y - rc.top
        in_band = (4 * s <= ry <= _BAND_H * s) and (104 * s <= rx <= w - _BAND_RIGHT_RESERVE * s)
        in_head = (_DRAG_X0 * s <= rx <= _DRAG_X1_RATIO * w and _DRAG_Y0 * s <= ry <= _DRAG_Y1 * s)
        if in_band or in_head:
            if _HOST.get("maximized"):
                # a press alone must not un-maximize; wait until the mouse moves
                _HOST["maxpress"] = {"sx": pt.x, "sy": pt.y, "mx": rc.left, "mw": w}
                return
            _HOST["drag"] = {"sx": pt.x, "sy": pt.y, "left": rc.left, "top": rc.top, "w": w, "h": h}
            return

    mp = _HOST.get("maxpress")
    if mp is not None:
        if not down:
            _HOST["maxpress"] = None
        elif abs(pt.x - mp["sx"]) + abs(pt.y - mp["sy"]) >= int(round(5 * s)):
            # dragging a maximized window restores it under the cursor first
            _HOST["maxpress"] = None
            ratio = (mp["sx"] - mp["mx"]) / max(1, mp["mw"])
            _restore_window()
            u.GetWindowRect(host, ctypes.byref(rc))
            w, h = rc.right - rc.left, rc.bottom - rc.top
            work = _HOST["work"]
            nx = int(round(pt.x - ratio * w))
            ny = int(round(pt.y - 30 * s))
            nx = max(work[0] - w + 320, min(work[0] + work[2] - 320, nx))
            ny = max(work[1], min(work[1] + work[3] - 140, ny))
            u.SetWindowPos(host, 0, nx, ny, 0, 0, _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_NOSIZE)
            _HOST["drag"] = {"sx": pt.x, "sy": pt.y, "left": nx, "top": ny, "w": w, "h": h}
            return

    if _HOST["drag"]:
        if released:
            _HOST["drag"] = None
            return
        d = _HOST["drag"]
        left, top, ww, wh = _HOST["work"]
        nx = d["left"] + (pt.x - d["sx"])
        ny = d["top"] + (pt.y - d["sy"])
        # keep at least a slice of the window inside the work area
        nx = max(left - d["w"] + 320, min(left + ww - 320, nx))
        ny = max(top, min(top + wh - 140, ny))
        u.SetWindowPos(host, 0, nx, ny, 0, 0, _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_NOSIZE)
        return

    if _HOST["resize"]:
        if released:
            _HOST["resize"] = None
            return
        r = _HOST["resize"]
        e = r["edge"]
        l, t, rr, bb = r["rect"]
        dx, dy = pt.x - r["sx"], pt.y - r["sy"]
        if e & 1:
            l = min(l + dx, rr - _HOST["min_w"])
        if e & 2:
            rr = max(rr + dx, l + _HOST["min_w"])
        if e & 4:
            t = min(t + dy, bb - _HOST["min_h"])
        if e & 8:
            bb = max(bb + dy, t + _HOST["min_h"])
        u.SetWindowPos(host, 0, l, t, rr - l, bb - t, _SWP_NOZORDER | _SWP_NOACTIVATE)
        return


def _host_wndproc(hwnd, msg, wp, lp):
    u = _win32()
    try:
        if msg == _WM_SIZE:
            _layout_child()
            _apply_corners(not _HOST.get("maximized"))
            return 0
        if msg == _WM_ACTIVATE:
            if (wp & 0xFFFF) != 0:
                had = _page_has_focus()
                if _HOST.get("debug"):
                    print(f"[launcher] WM_ACTIVATE wp={wp & 0xFFFF} page_focus={had} t={time.time():.3f}", flush=True)
                _focus_child()
                if not had:
                    _arm_focus()
            return 0
        if msg == _WM_SETFOCUS:
            had = _page_has_focus()
            if _HOST.get("debug"):
                print(f"[launcher] WM_SETFOCUS page_focus={had} t={time.time():.3f}", flush=True)
            _focus_child()
            if not had:
                _arm_focus()
            return 0
        if msg == _WM_TIMER:
            _tick()
            return 0
        if msg == _WM_CLOSE:
            child = _HOST.get("child")
            if child and u.IsWindow(child):
                u.PostMessageW(child, _WM_CLOSE, 0, 0)
            u.DestroyWindow(hwnd)
            return 0
        if msg == _WM_DESTROY:
            u.PostQuitMessage(0)
            return 0
    except Exception as exc:  # never let an exception escape into Win32
        if _HOST.get("debug"):
            print(f"[launcher] wndproc error: {exc}", flush=True)
    return u.DefWindowProcW(hwnd, msg, wp, lp)


def _register_host_class() -> str | None:
    u = _win32()
    if _HOST.get("cls"):
        return _HOST["cls"]
    cls = "OluFrameHostV1"
    wc = _WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
    wc.style = 0
    proc = _WNDPROC(_host_wndproc)
    _HOST["proc_ref"] = proc  # keep callback alive
    wc.lpfnWndProc = proc
    wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
    wc.hCursor = u.LoadCursorW(0, 32512)  # IDC_ARROW
    brush = ctypes.windll.gdi32.CreateSolidBrush(0x00F3F8FF)  # #FFF8F3 cream (BGR)
    _HOST["brush"] = brush
    wc.hbrBackground = brush
    wc.lpszClassName = cls
    if not u.RegisterClassExW(ctypes.byref(wc)):
        err = ctypes.windll.kernel32.GetLastError()
        if err not in (0, 1410):  # 1410 = class already exists
            return None
    _HOST["cls"] = cls
    return cls


def _launch_frameless(kind: str, exe: str, url: str, data_dir: Path, baseline: set[int], debug: bool,
                      icon_path: str = "") -> int | None:
    """Create a borderless host window and host the browser's app window inside it."""
    try:
        u = _win32()
    except Exception:
        return None
    scale = _dpi_scale()
    lx, ly, lw, lh = compute_window_rect()
    x, y, w, h = int(round(lx * scale)), int(round(ly * scale)), int(round(lw * scale)), int(round(lh * scale))
    title_h = int(round(_CHROMIUM_TITLE_DIP * scale)) + 2
    border = int(round(_CHROMIUM_BORDER_DIP * scale)) + 2
    _HOST.update({
        "hwnd": None, "child": None, "proc": None, "frame": None,
        "border": border, "title_h": title_h, "scale": scale,
        "drag": None, "resize": None, "prev_down": False, "debug": debug,
        "min_w": int(1180 * scale), "min_h": int(760 * scale), "work": work_area(),
        "prime": 0, "prime_next": 0.0, "frame_deadline": 0.0,
        "clip_l": max(1, int(round(scale))), "clip_r": max(1, int(round(scale))) + 2,
        "maximized": False, "restore_rect": None, "round_mode": "", "maxpress": None,
    })
    cls = _register_host_class()
    if not cls:
        return None
    hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
    host = u.CreateWindowExW(
        _WS_EX_APPWINDOW, cls, f"{APP_TITLE} v{VERSION}",
        _WS_POPUP | _WS_VISIBLE | _WS_CLIPCHILDREN | _WS_CLIPSIBLINGS,
        x, y, w, h, 0, 0, hinst, None,
    )
    if not host:
        return None
    _HOST["hwnd"] = host
    _enable_rounding(host)
    # window icon (taskbar / Alt+Tab)
    if icon_path and Path(icon_path).is_file():
        try:
            cx = u.GetSystemMetrics(_SM_CXICON)
            cx_s = u.GetSystemMetrics(_SM_CXSMICON)
            hi = u.LoadImageW(0, icon_path, _IMAGE_ICON, cx, cx, _LR_LOADFROMFILE)
            hi_s = u.LoadImageW(0, icon_path, _IMAGE_ICON, cx_s, cx_s, _LR_LOADFROMFILE)
            if hi:
                u.SendMessageW(host, _WM_SETICON, 1, hi)
            if hi_s:
                u.SendMessageW(host, _WM_SETICON, 0, hi_s)
        except Exception:
            pass

    # launch the browser sized so that its page content exactly fills the host
    profile = data_dir / "browser"
    bw = int(round((w + 2 * border) / scale))
    bh = int(round((h + title_h + border) / scale))
    cmd = [exe] + browser_args(url, profile, (lx, ly, bw, bh))
    try:
        proc = subprocess.Popen(
            cmd, creationflags=CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
        )
    except OSError:
        u.DestroyWindow(host)
        _HOST["hwnd"] = None
        return None
    _HOST["proc"] = proc
    if debug:
        print(f"[launcher] {kind} launched pid={proc.pid} (frameless) url={url}", flush=True)

    child = None
    deadline = time.time() + 14.0
    while time.time() < deadline:
        wins = [hw for hw in find_app_windows() if hw not in baseline and hw != host]
        if wins:
            child = wins[0]
            break
        if proc.poll() is not None and time.time() > deadline - 10.0:
            # browser process already gone and no window showed up: give hand-off a moment
            pass
        time.sleep(0.2)
    if not child:
        if debug:
            print("[launcher] no app window appeared for frameless host", flush=True)
        try:
            u.DestroyWindow(host)
        except Exception:
            pass
        _HOST["hwnd"] = None
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
        # drain a possible WM_QUIT posted by DestroyWindow
        msg = wt.MSG()
        while u.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
            pass
        return None

    _HOST["child"] = child
    try:
        u.ShowWindow(child, _SW_HIDE)
        u.SetParent(child, host)
        st = u.GetWindowLongPtrW(child, -16) & 0xFFFFFFFF
        st = (st & ~_WS_POPUP) | _WS_CHILD
        u.SetWindowLongPtrW(child, -16, st)
        ex = u.GetWindowLongPtrW(child, -20) & 0xFFFFFFFF
        ex = (ex & ~_WS_EX_APPWINDOW) | _WS_EX_TOOLWINDOW
        u.SetWindowLongPtrW(child, -20, ex)
        _layout_child()
        u.SetWindowPos(child, 0, 0, 0, 0, 0,
                       _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED | _SWP_NOSIZE | _SWP_NOMOVE | 0x0004)
        u.ShowWindow(child, _SW_SHOW)
        u.ShowWindow(host, _SW_SHOW)
        _focus_child()
        _HOST["frame_deadline"] = time.time() + 4.0
        _arm_focus()
        u.SetTimer(host, 1, 25, None)
    except Exception as exc:
        if debug:
            print(f"[launcher] reparent failed: {exc}", flush=True)
        try:
            u.DestroyWindow(host)
        except Exception:
            pass
        _HOST["hwnd"] = None
        return None

    if debug:
        print(f"[launcher] frameless window ready ({kind}) url={url}", flush=True)

    msg = wt.MSG()
    while True:
        r = u.GetMessageW(ctypes.byref(msg), 0, 0, 0)
        if r <= 0:
            break
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))

    # session ended: make sure the browser process is gone too
    try:
        proc.wait(timeout=2.5)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    _HOST.update({"hwnd": None, "child": None, "proc": None, "frame": None, "drag": None, "resize": None,
                  "prev_down": False, "prime": 0, "frame_deadline": 0.0, "maximized": False,
                  "restore_rect": None, "round_mode": "", "maxpress": None})
    if debug:
        print("[launcher] frameless session closed", flush=True)
    return 0


# ── windowed fallback (Chromium app window with title bar) ───
def _watch_session(proc: subprocess.Popen, url: str, baseline: set[int], debug: bool) -> int | None:
    """Keep the server alive while our app window exists.

    Returns 0 when the session ended normally (window closed), or None when the
    browser failed to open a window at all (caller should try the next host).
    """
    host = url.split("://", 1)[-1].split("/", 1)[0]  # e.g. 127.0.0.1:54321
    t0 = time.time()
    saw = False
    gone_at = None
    announced = False
    while True:
        now = time.time()
        alive = proc.poll() is None
        wins = [h for h in find_app_windows(host) if h not in baseline]
        present = bool(wins)
        if present:
            if not announced:
                announced = True
                if debug:
                    print(f"[launcher] app window ready (pid alive={alive}) url={url}", flush=True)
            saw = True
            gone_at = None
        elif saw:
            if gone_at is None:
                gone_at = now
            elif now - gone_at >= 1.2:
                if debug:
                    print("[launcher] window closed, shutting down", flush=True)
                return 0
        if not alive and not saw:
            # The spawned browser process exited before any window showed up.
            # Give hand-offs a few seconds to produce the window, then treat it
            # as a failed launch so the caller can try the next browser.
            if now - t0 >= 5.0:
                if debug:
                    print("[launcher] browser exited without opening a window", flush=True)
                return None
            if now - t0 >= 2.0 and not announced:
                announced = True
                if debug:
                    print("[launcher] browser process exited early, waiting for hand-off window...", flush=True)
        time.sleep(0.35)


def _launch_browser(kind: str, exe: str, url: str, data_dir: Path, baseline: set[int], debug: bool) -> int | None:
    """Try to host the app in a Chromium app window. Returns exit code or None on failure."""
    profile = data_dir / "browser"
    rect = compute_window_rect()
    cmd = [exe] + browser_args(url, profile, rect)
    try:
        proc = subprocess.Popen(
            cmd,
            creationflags=CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError:
        return None
    if debug:
        print(f"[launcher] {kind} launched pid={proc.pid} url={url}", flush=True)
    try:
        return _watch_session(proc, url, baseline, debug)
    except KeyboardInterrupt:
        return 0


def _launch_webview(url: str, debug: bool) -> int | None:
    try:
        import webview  # type: ignore
    except Exception:
        return None
    try:
        webview.create_window(
            f"{APP_TITLE} v{VERSION}",
            url=url,
            width=1440,
            height=900,
            min_size=(1180, 760),
            background_color="#FFF8F3",
            text_select=True,
        )
        webview.start(debug=debug, private_mode=False)
        return 0
    except Exception as exc:  # pragma: no cover - environment specific
        if debug:
            print(f"[launcher] webview failed: {exc}", flush=True)
        return None


def open_app_window(url: str, data_dir: Path, debug: bool = False, prefer: str = "auto", icon_path: str = "") -> int:
    """Open the app window and block until the user closes it.

    ``prefer`` may be ``auto``, ``edge``, ``chrome``, ``webview`` or ``browser``.
    """
    # Windows that already exist (e.g. a stale window from a previous run) must
    # not be mistaken for the window of this session.
    host = url.split("://", 1)[-1].split("/", 1)[0]
    baseline = set(find_app_windows(host))
    browsers = find_browsers()
    if prefer in ("auto", "edge", "chrome"):
        order = browsers if prefer == "auto" else [b for b in browsers if b[0] == prefer]
        for kind, exe in order:
            rc = _launch_frameless(kind, exe, url, data_dir, baseline, debug, icon_path=icon_path)
            if rc is not None:
                return rc
            # fall back to a normal Chromium app window (with title bar)
            rc = _launch_browser(kind, exe, url, data_dir, baseline, debug)
            if rc is not None:
                return rc
    if prefer in ("auto", "webview"):
        rc = _launch_webview(url, debug)
        if rc is not None:
            return rc
    # Last resort: default browser tab
    try:
        webbrowser.open(url)
    except Exception:
        pass
    print(f"请在浏览器中打开：{url}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0
