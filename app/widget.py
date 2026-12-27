# -*- coding: utf-8 -*-
"""Desktop floating widget for 恋爱日志 (v1.4).

A tiny always-on-top card that sits on the desktop and shows how long you two have
been together plus the next countdown (anniversary / milestone / plan).  It is
rendered off-screen with Pillow and shown through a Win32 layered window
(``UpdateLayeredWindow``), so it needs no browser and no extra dependencies.

Interaction: drag anywhere to move (position is remembered), double-click to open
the main window, right-click for a small menu (open / hide).  Everything Win32 is
best-effort: if anything fails the app keeps working without the widget.
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from datetime import date
from ctypes import wintypes as wt
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

W_LOGICAL = 240
H_LOGICAL = 108
W_VERTICAL = 148
W_MINI = 96

THEMES = {
    "rose": {"bg": (255, 247, 248, 246), "border": (240, 196, 208, 255), "accent": (224, 86, 120, 255),
             "ink": (62, 42, 48, 255), "sub": (146, 110, 120, 255)},
    "peach": {"bg": (255, 248, 242, 246), "border": (245, 205, 176, 255), "accent": (232, 122, 82, 255),
              "ink": (70, 46, 36, 255), "sub": (150, 114, 96, 255)},
    "dusk": {"bg": (43, 36, 56, 246), "border": (92, 76, 122, 255), "accent": (244, 142, 170, 255),
             "ink": (246, 240, 250, 255), "sub": (190, 174, 210, 255)},
    "taro": {"bg": (248, 245, 255, 246), "border": (210, 196, 240, 255), "accent": (132, 104, 210, 255),
             "ink": (56, 46, 86, 255), "sub": (130, 116, 164, 255)},
}

_MILESTONES = [
    (50, "相守 50 天"), (100, "相守 100 天"), (200, "相守 200 天"), (300, "相守 300 天"),
    (365, "相守一周年"), (520, "相守 520 天"), (600, "相守 600 天"), (800, "相守 800 天"),
    (1000, "相守 1000 天"), (1314, "相守 1314 天"), (1500, "相守 1500 天"), (2000, "相守 2000 天"),
    (2500, "相守 2500 天"), (3000, "相守 3000 天"), (3650, "相守十周年"),
]


# ── pure data / rendering (no Win32, easy to test) ───────────
def _parse_date(s: str):
    try:
        return date.fromisoformat((s or "").strip()[:10])
    except Exception:
        return None


def next_anniversary(anns, today: date):
    """(title, days) of the nearest upcoming anniversary (solar or lunar), or None."""
    import lunar as lunar_mod
    best = None
    for a in anns or []:
        try:
            cand = lunar_mod.next_occurrence(a, today)
        except Exception:
            cand = None
        if cand is None or cand < today:
            continue
        diff = (cand - today).days
        if best is None or diff < best[1]:
            best = ((a.get("title") or "纪念日"), diff)
    return best


def widget_data(state: dict, today: date | None = None) -> dict:
    """Text content for the floating widget: days together + the nearest countdown."""
    today = today or date.today()
    s = (state or {}).get("settings") or {}
    sd = _parse_date(s.get("startDate") or "")
    days = max(1, (today - sd).days + 1) if sd else 0
    couple = f"{s.get('recipient', '')} & {s.get('sender', '')}".strip(" &") or "我们的恋爱日志"
    cands = []  # (diff, priority, text)
    ann = next_anniversary((state or {}).get("anniversaries") or [], today)
    if ann:
        title, diff = ann
        text = f"今天就是 {title}" if diff == 0 else f"距离 {title} 还有 {diff} 天"
        cands.append((diff, 0, text))
    if days:
        for need, label in _MILESTONES:
            if need >= days:
                diff = need - days
                text = f"今天{label}" if diff == 0 else f"距离{label}还有 {diff} 天"
                cands.append((diff, 0, text))
                break
    for p in (state or {}).get("plans") or []:
        if p.get("done"):
            continue
        pd = _parse_date(p.get("date") or "")
        if not pd or pd < today:
            continue
        diff = (pd - today).days
        title = p.get("title") or "计划"
        text = f"今天的计划：{title}" if diff == 0 else (f"明天的计划：{title}" if diff == 1 else f"{diff} 天后的计划：{title}")
        cands.append((diff, 1, text))
    cands.sort(key=lambda x: (x[0], x[1]))
    note = cands[0][2] if cands else "记录属于你们的每一天"
    daily = ""
    try:
        from questions import daily_question
        qid = ((state or {}).get("daily") or {}).get("qid")
        if qid is not None:
            daily = daily_question(int(qid))
    except Exception:
        daily = ""
    return {"days": days, "couple": couple, "note": note, "daily": daily}


def _widget_style(s: dict) -> tuple:
    """Resolve (theme_key, opacity%, show flags) from the state settings (camelCase, v1.7)."""
    s = s or {}
    tk = str(s.get("widgetTheme") or s.get("widget_theme") or "follow")
    if tk in ("", "follow"):
        tk = str(s.get("theme") or "rose")
    if tk not in THEMES:
        tk = "rose"
    try:
        op = int(float(s.get("widgetOpacity", s.get("widget_opacity", 96)) or 96))
    except (TypeError, ValueError):
        op = 96
    op = max(40, min(100, op))
    show = {
        "days": bool(s.get("widgetShowDays", s.get("widget_show_days", "1") not in ("0", False, "false"))),
        "couple": bool(s.get("widgetShowCouple", s.get("widget_show_couple", "1") not in ("0", False, "false"))),
        "note": bool(s.get("widgetShowNote", s.get("widget_show_note", "1") not in ("0", False, "false"))),
        "daily": bool(s.get("widgetShowDaily", s.get("widget_show_daily", "0") in ("1", True, "true"))),
    }
    if not any(show.values()):
        show["days"] = True
    return tk, op, show


def _widget_shape(s: dict) -> str:
    """v1.8 widget shape: card (default) / vertical / mini."""
    sh = str((s or {}).get("widgetShape") or (s or {}).get("widget_shape") or "card")
    return sh if sh in ("card", "vertical", "mini") else "card"


def _font(size: int, bold: bool = False):
    windir = os.environ.get("WINDIR", r"C:\Windows")
    names = ["msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc"] if bold else ["msyh.ttc", "simhei.ttf", "simsun.ttc"]
    for n in names:
        try:
            return ImageFont.truetype(str(Path(windir) / "Fonts" / n), size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def _fit(draw, text: str, font, max_w: float) -> str:
    if draw.textlength(text, font=font) <= max_w:
        return text
    while len(text) > 1 and draw.textlength(text + "…", font=font) > max_w:
        text = text[:-1]
    return text + "…"


def _draw_heart(d, cx: float, cy: float, r: float, fill):
    """Draw a filled heart (font-independent, so no missing-glyph tofu boxes)."""
    import math
    pts = []
    for i in range(40):
        t = 2 * math.pi * i / 40
        x = 16 * (math.sin(t) ** 3)
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * r / 16.0, cy + y * r / 16.0))
    d.polygon(pts, fill=fill)


def _wrap(draw, text: str, font, max_w: float, max_lines: int = 2) -> list:
    lines, cur = [], ""
    for ch in str(text or ""):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            if len(lines) >= max_lines:
                break
            continue
        if draw.textlength(cur + ch, font=font) > max_w and cur:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
        else:
            cur += ch
    if len(lines) < max_lines and cur:
        lines.append(cur)
    if len(lines) == max_lines and len("".join(lines)) < len(str(text or "").replace("\n", "")):
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _probe():
    return ImageDraw.Draw(Image.new("RGB", (1, 1)))


def _render_card(data, theme, alpha, show, scale, expanded=False):
    bg = (theme["bg"][0], theme["bg"][1], theme["bg"][2], alpha)
    border = (theme["border"][0], theme["border"][1], theme["border"][2], alpha)
    rows = []
    if show["couple"]:
        rows.append(("couple", data["couple"]))
    if show["note"]:
        rows.append(("note", data["note"]))
    if show["daily"] and not expanded:
        rows.append(("daily", ("今日一问：" + data["daily"]) if data.get("daily") else ""))
    rows = [(k, t) for k, t in rows if t]
    pad = 16
    max_w = W_LOGICAL - pad * 2
    f_small = _font(max(9, int(round(12 * scale))))
    exp_lines = _wrap(_probe(), data["daily"], f_small, max_w, 4) if (expanded and data.get("daily")) else []
    if not show["days"] and not rows and not exp_lines:
        show = dict(show, days=True)
    exp_h = (18 + len(exp_lines) * 15 + 2) if exp_lines else 0
    y_end = 68 if show["days"] else 14
    y_end += len(rows) * 16 + exp_h
    h_logical = max(48, y_end + 8)
    w = max(1, int(round(W_LOGICAL * scale)))
    h = max(1, int(round(h_logical * scale)))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    radius = max(4, int(round(22 * scale)))
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=bg, outline=border,
                        width=max(1, int(round(scale))))
    p = int(round(pad * scale))
    f_big = _font(max(14, int(round(30 * scale))), bold=True)
    if show["days"]:
        # header row: heart + "在一起"
        _draw_heart(d, p + 6 * scale, 17 * scale, 6.5 * scale, theme["accent"])
        d.text((p + int(round(18 * scale)), int(round(11 * scale))), "在一起", font=f_small, fill=theme["sub"])
        # big day counter
        big = f"第 {data['days']:,} 天" if data["days"] else "恋爱日志"
        d.text((p, int(round(30 * scale))), big, font=f_big, fill=theme["ink"])
    y = y_end - exp_h - len(rows) * 16
    if not show["days"]:
        y = 14
    for kind, text in rows:
        fill = theme["accent"] if kind in ("note", "daily") else theme["sub"]
        line = _fit(d, text, f_small, max_w)
        d.text((p, int(round(y * scale))), line, font=f_small, fill=fill)
        y += 16
    if exp_lines:
        y += 2
        d.text((p, int(round(y * scale))), "今日一问", font=f_small, fill=theme["accent"])
        y += 18
        for ln in exp_lines:
            d.text((p, int(round(y * scale))), ln, font=f_small, fill=theme["ink"])
            y += 15
    return img


def _render_vertical(data, theme, alpha, show, scale, expanded=False):
    bg = (theme["bg"][0], theme["bg"][1], theme["bg"][2], alpha)
    border = (theme["border"][0], theme["border"][1], theme["border"][2], alpha)
    pad = 14
    max_w = W_VERTICAL - pad * 2
    f_small = _font(max(9, int(round(12 * scale))))
    f_big = _font(max(15, int(round(21 * scale))), bold=True)
    probe = _probe()
    blocks = []  # (kind, lines, colour)
    if show["couple"] and data.get("couple"):
        blocks.append(("couple", _wrap(probe, data["couple"], f_small, max_w, 2), theme["sub"]))
    if show["note"] and data.get("note"):
        blocks.append(("note", _wrap(probe, data["note"], f_small, max_w, 2), theme["accent"]))
    if expanded and data.get("daily"):
        blocks.append(("daily-exp", _wrap(probe, data["daily"], f_small, max_w, 5), theme["ink"]))
    elif show["daily"] and data.get("daily"):
        blocks.append(("daily", _wrap(probe, "今日一问：" + data["daily"], f_small, max_w, 2), theme["accent"]))
    if not show["days"] and not blocks:
        show = dict(show, days=True)

    def block_h(kind, lines):
        return len(lines) * 16 + (16 if kind == "daily-exp" else 0) + 3

    y_end = 88 if show["days"] else 14
    for kind, lines, _c in blocks:
        y_end += block_h(kind, lines)
    h_logical = max(48, y_end + 6)
    w = max(1, int(round(W_VERTICAL * scale)))
    h = max(1, int(round(h_logical * scale)))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    radius = max(4, int(round(20 * scale)))
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=bg, outline=border,
                        width=max(1, int(round(scale))))
    p = int(round(pad * scale))
    if show["days"]:
        _draw_heart(d, w / 2, 24 * scale, 7 * scale, theme["accent"])
        d.text((w / 2, int(round(44 * scale))), "在一起", font=f_small, fill=theme["sub"], anchor="mm")
        big = f"第 {data['days']:,} 天" if data["days"] else "恋爱日志"
        big = _fit(d, big, f_big, max_w * scale)
        d.text((w / 2, int(round(69 * scale))), big, font=f_big, fill=theme["ink"], anchor="mm")
    y = y_end - sum(block_h(kind, lines) for kind, lines, _c in blocks)
    if not show["days"]:
        y = 14
    for kind, lines, color in blocks:
        if kind == "daily-exp":
            d.text((p, int(round(y * scale))), "今日一问", font=f_small, fill=theme["accent"])
            y += 16
            color = theme["ink"]
        for ln in lines:
            d.text((p, int(round(y * scale))), ln, font=f_small, fill=color)
            y += 16
        y += 3
    return img


def _render_mini(data, theme, alpha, scale):
    bg = (theme["bg"][0], theme["bg"][1], theme["bg"][2], alpha)
    border = (theme["border"][0], theme["border"][1], theme["border"][2], alpha)
    w = max(1, int(round(W_MINI * scale)))
    h = w
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, w - 1, h - 1), fill=bg, outline=border, width=max(1, int(round(2 * scale))))
    f_num = _font(max(13, int(round(24 * scale))), bold=True)
    f_small = _font(max(8, int(round(11 * scale))))
    _draw_heart(d, w / 2, 24 * scale, 6.5 * scale, theme["accent"])
    if data["days"]:
        d.text((w / 2, int(round(51 * scale))), f"{data['days']:,}", font=f_num, fill=theme["ink"], anchor="mm")
        d.text((w / 2, int(round(75 * scale))), "天", font=f_small, fill=theme["sub"], anchor="mm")
    else:
        d.text((w / 2, int(round(56 * scale))), "LOVE", font=f_small, fill=theme["sub"], anchor="mm")
    return img


def build_image(state: dict, today: date | None = None, scale: float = 1.0, expanded: bool = False) -> Image.Image:
    """Render the widget as an RGBA image (transparent rounded corners).

    v1.8 shapes: ``card`` (landscape card), ``vertical`` (narrow tall card) and ``mini``
    (round badge).  ``expanded`` reveals the full today's question; expanding a mini
    widget temporarily switches it to the vertical card.
    """
    data = widget_data(state, today)
    s = ((state or {}).get("settings") or {})
    theme_key, opacity, show = _widget_style(s)
    theme = THEMES.get(theme_key, THEMES["rose"])
    alpha = max(1, min(255, int(round(255 * opacity / 100.0))))
    shape = _widget_shape(s)
    if shape == "mini":
        if expanded:
            return _render_vertical(data, theme, alpha, show, scale, expanded=True)
        return _render_mini(data, theme, alpha, scale)
    if shape == "vertical":
        return _render_vertical(data, theme, alpha, show, scale, expanded=expanded)
    return _render_card(data, theme, alpha, show, scale, expanded=expanded)


# ── Win32 layered window ─────────────────────────────────────
_WM_DESTROY = 0x0002
_WM_MOVE = 0x0003
_WM_CLOSE = 0x0010
_WM_TIMER = 0x0113
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_NCHITTEST = 0x0084
_WM_NCLBUTTONDBLCLK = 0x00A3
_WM_NCRBUTTONUP = 0x00A5
_WM_RBUTTONUP = 0x0205
_WM_EXITSIZEMOVE = 0x0232
_WM_APP = 0x8000
_HTTRANSPARENT = -1
_HTCAPTION = 2
_MK_LBUTTON = 0x0001
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040
_CS_DBLCLKS = 0x0008
_SW_HIDE = 0
_HWND_TOPMOST = -1
_WS_POPUP = 0x80000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_ULW_ALPHA = 2
_TPM_RIGHTBUTTON = 0x0002
_TPM_RETURNCMD = 0x0100
_SPI_GETWORKAREA = 0x0030

_LRESULT = ctypes.c_longlong
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def _dpi_scale() -> float:
    try:
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        hdc = u.GetDC(0)
        dpi = g.GetDeviceCaps(hdc, 88)
        u.ReleaseDC(0, hdc)
        return max(1.0, min(3.0, dpi / 96.0)) if dpi else 1.0
    except Exception:
        return 1.0


def _work_area():
    try:
        r = wt.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, 1280, 800


class _Widget:
    def __init__(self, store, data_dir: Path, on_open=None):
        self.store = store
        self.data_dir = Path(data_dir)
        self.on_open = on_open
        self.hwnd = None
        self.shown = False
        self.want_shown = False
        self.expanded = False
        self._drag = None
        self._pending_click = False
        self._suppress_up = False
        self.scale = _dpi_scale()
        self.w = max(1, int(round(W_LOGICAL * self.scale)))
        self.h = max(1, int(round(H_LOGICAL * self.scale)))
        self.u = ctypes.windll.user32
        self.g = ctypes.windll.gdi32
        self.k = ctypes.windll.kernel32
        self._proc = None
        self._configure_api()

    def _configure_api(self):
        u, g, k = self.u, self.g, self.k
        u.DefWindowProcW.restype = _LRESULT
        u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.CreateWindowExW.restype = wt.HWND
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u.RegisterClassExW.argtypes = [ctypes.c_void_p]
        u.LoadCursorW.restype = wt.HANDLE
        u.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
        u.DestroyWindow.argtypes = [wt.HWND]
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
        u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
        u.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
        u.SetCapture.restype = wt.HWND
        u.SetCapture.argtypes = [wt.HWND]
        u.ReleaseCapture.restype = wt.BOOL
        u.ReleaseCapture.argtypes = []
        u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
        u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.UpdateLayeredWindow.restype = wt.BOOL
        u.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC,
                                          ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        u.GetDC.restype = wt.HDC
        u.GetDC.argtypes = [wt.HWND]
        u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        u.CreatePopupMenu.restype = wt.HMENU
        u.AppendMenuW.restype = wt.BOOL
        u.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
        u.TrackPopupMenu.restype = ctypes.c_int
        u.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
        u.DestroyMenu.argtypes = [wt.HMENU]
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
        k.GetModuleHandleW.restype = wt.HMODULE
        k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        g.CreateCompatibleDC.restype = wt.HDC
        g.CreateCompatibleDC.argtypes = [wt.HDC]
        g.DeleteDC.argtypes = [wt.HDC]
        g.CreateDIBSection.restype = wt.HANDLE
        g.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
        g.SelectObject.restype = wt.HANDLE
        g.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
        g.DeleteObject.argtypes = [wt.HANDLE]

    # ── position persistence ──
    def _pos_file(self) -> Path:
        return self.data_dir / "widget_pos.json"

    def _load_pos(self):
        try:
            obj = json.loads(self._pos_file().read_text(encoding="utf-8"))
            x, y = int(obj.get("x")), int(obj.get("y"))
            if -20000 < x < 20000 and -20000 < y < 20000:
                return x, y
        except Exception:
            pass
        l, t, r, b = _work_area()
        return int(r - self.w - 24 * self.scale), int(b - self.h - 20 * self.scale)

    def _save_pos(self):
        if not self.hwnd:
            return
        try:
            rc = wt.RECT()
            if self.u.GetWindowRect(self.hwnd, ctypes.byref(rc)):
                self._pos_file().write_text(json.dumps({"x": rc.left, "y": rc.top}), encoding="utf-8")
        except Exception:
            pass

    # ── painting ──
    def refresh(self):
        if not self.hwnd:
            return
        try:
            st = self.store.get_state()
        except Exception:
            return
        try:
            img = build_image(st, scale=self.scale, expanded=self.expanded)
            self._paint(img)
        except Exception:
            pass

    def _paint(self, img: Image.Image):
        u, g = self.u, self.g
        w, h = img.size
        if (w, h) != (self.w, self.h):
            self.w, self.h = w, h
            if self.hwnd and self.shown:
                try:
                    u.SetWindowPos(self.hwnd, _HWND_TOPMOST, 0, 0, w, h,
                                   _SWP_NOMOVE | _SWP_NOACTIVATE | _SWP_SHOWWINDOW)
                except Exception:
                    pass
        r, gg, b, a = img.split()
        r = ImageChops.multiply(r, a)
        gg = ImageChops.multiply(gg, a)
        b = ImageChops.multiply(b, a)
        bgra = Image.merge("RGBA", (b, gg, r, a)).tobytes()
        hdc_screen = u.GetDC(0)
        hdc_mem = g.CreateCompatibleDC(hdc_screen)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = g.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        try:
            if hbmp and bits:
                old = g.SelectObject(hdc_mem, hbmp)
                ctypes.memmove(bits, bgra, len(bgra))
                size = wt.SIZE(w, h)
                src = wt.POINT(0, 0)
                blend = _BLENDFUNCTION(0, 0, 255, 1)
                u.UpdateLayeredWindow(self.hwnd, hdc_screen, None, ctypes.byref(size), hdc_mem,
                                      ctypes.byref(src), 0, ctypes.byref(blend), _ULW_ALPHA)
                g.SelectObject(hdc_mem, old)
        finally:
            if hbmp:
                g.DeleteObject(hbmp)
            g.DeleteDC(hdc_mem)
            u.ReleaseDC(0, hdc_screen)

    # ── show / hide / menu ──
    def show(self):
        if not self.hwnd:
            return
        x, y = self._load_pos()
        self.u.SetWindowPos(self.hwnd, _HWND_TOPMOST, int(x), int(y), self.w, self.h, _SWP_NOACTIVATE | _SWP_SHOWWINDOW)
        self.shown = True
        self.refresh()

    def hide(self):
        if not self.hwnd:
            return
        self._save_pos()
        self.u.ShowWindow(self.hwnd, _SW_HIDE)
        self.shown = False

    # ── v1.8 drag / click (click toggles today's question, double click opens the app) ──
    def _on_lbutton_down(self):
        if not self.hwnd:
            return
        try:
            pt = wt.POINT()
            self.u.GetCursorPos(ctypes.byref(pt))
            rc = wt.RECT()
            self.u.GetWindowRect(self.hwnd, ctypes.byref(rc))
            self._drag = {"cx": pt.x, "cy": pt.y, "wx": rc.left, "wy": rc.top, "moved": False}
            self._suppress_up = False
            self.u.SetCapture(self.hwnd)
        except Exception:
            self._drag = None

    def _on_mouse_move(self, wp):
        d = self._drag
        if not d or not (wp & _MK_LBUTTON):
            return
        try:
            pt = wt.POINT()
            self.u.GetCursorPos(ctypes.byref(pt))
            dx, dy = pt.x - d["cx"], pt.y - d["cy"]
            if abs(dx) > 3 or abs(dy) > 3:
                d["moved"] = True
            if d["moved"]:
                self.u.SetWindowPos(self.hwnd, _HWND_TOPMOST, d["wx"] + dx, d["wy"] + dy, 0, 0,
                                    _SWP_NOSIZE | _SWP_NOACTIVATE)
        except Exception:
            pass

    def _on_lbutton_up(self):
        d, self._drag = self._drag, None
        try:
            self.u.ReleaseCapture()
        except Exception:
            pass
        if self._suppress_up:
            self._suppress_up = False
            return
        if not d:
            return
        if d["moved"]:
            self._save_pos()
            return
        # wait a moment so a double click does not also toggle the question
        self._pending_click = True
        try:
            self.u.SetTimer(self.hwnd, 2, 240, None)
        except Exception:
            self._pending_click = False

    def _on_dblclick(self):
        self._pending_click = False
        self._suppress_up = True
        try:
            self.u.KillTimer(self.hwnd, 2)
        except Exception:
            pass
        self._open_main()

    def _on_timer(self, timer_id):
        if timer_id == 2:
            try:
                self.u.KillTimer(self.hwnd, 2)
            except Exception:
                pass
            if self._pending_click:
                self._pending_click = False
                self.expanded = not self.expanded
                self.refresh()
        elif timer_id == 1 and self.shown:
            self.refresh()

    def _popup_menu(self):
        u = self.u
        try:
            pt = wt.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            cur_shape = _widget_shape({"widget_shape": self.store.settings_map().get("widget_shape", "card")})
            shape_label = {"card": "横版卡片", "vertical": "竖排小卡", "mini": "迷你圆形"}.get(cur_shape, "横版卡片")
            menu = u.CreatePopupMenu()
            u.AppendMenuW(menu, 0, 1, "打开恋爱日志")
            u.AppendMenuW(menu, 0, 5, "收起今日一问" if self.expanded else "展开今日一问")
            u.AppendMenuW(menu, 0, 4, "更换悬浮窗主题")
            u.AppendMenuW(menu, 0, 6, f"切换悬浮窗样式（当前：{shape_label}）")
            u.AppendMenuW(menu, 0, 2, "隐藏悬浮窗")
            u.AppendMenuW(menu, 0x800, 0, None)
            u.AppendMenuW(menu, 0, 3, "退出恋爱日志")
            u.SetForegroundWindow(self.hwnd)
            cmd = u.TrackPopupMenu(menu, _TPM_RETURNCMD | _TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
            u.DestroyMenu(menu)
            if cmd == 1:
                self._open_main()
            elif cmd == 5:
                self.expanded = not self.expanded
                self.refresh()
            elif cmd == 4:
                try:
                    cur = self.store.settings_map().get("widget_theme", "follow")
                    order = ["follow", "rose", "peach", "dusk", "taro"]
                    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "rose"
                    self.store._set_setting("widget_theme", nxt)
                    self.refresh()
                except Exception:
                    pass
            elif cmd == 6:
                try:
                    order = ["card", "vertical", "mini"]
                    nxt = order[(order.index(cur_shape) + 1) % len(order)] if cur_shape in order else "vertical"
                    self.store._set_setting("widget_shape", nxt)
                    self.refresh()
                except Exception:
                    pass
            elif cmd == 2:
                try:
                    self.store._set_setting("widget_enabled", "0")
                except Exception:
                    pass
                self.hide()
            elif cmd == 3:
                try:
                    self.store._set_setting("widget_enabled", "0")
                    self.hide()
                    import launcher
                    launcher.request_quit()
                except Exception:
                    pass
        except Exception:
            pass

    def _open_main(self):
        if self.on_open:
            try:
                self.on_open()
            except Exception:
                pass

    # ── window procedure ──
    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == _WM_TIMER:
                self._on_timer(wp)
                return 0
            if msg == _WM_LBUTTONDOWN:
                self._on_lbutton_down()
                return 0
            if msg == _WM_MOUSEMOVE:
                self._on_mouse_move(wp)
                return 0
            if msg == _WM_LBUTTONUP:
                self._on_lbutton_up()
                return 0
            if msg == _WM_LBUTTONDBLCLK:
                self._on_dblclick()
                return 0
            if msg == _WM_APP + 1:
                if wp == 1:
                    self.show()
                elif wp == 0:
                    self.hide()
                else:
                    self.refresh()
                return 0
            if msg == _WM_APP + 2:
                self.u.DestroyWindow(hwnd)
                return 0
            if msg == _WM_NCLBUTTONDBLCLK:
                self._open_main()
                return 0
            if msg in (_WM_NCRBUTTONUP, _WM_RBUTTONUP):
                self._popup_menu()
                return 0
            if msg == _WM_EXITSIZEMOVE:
                self._save_pos()
                return 0
            if msg == _WM_MOVE:
                if self.shown and not self._drag:
                    self._save_pos()
                return 0
            if msg == _WM_CLOSE:
                self.u.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                self.hwnd = None
                self.shown = False
                self.u.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return self.u.DefWindowProcW(hwnd, msg, wp, lp)

    def _create(self) -> bool:
        u, k = self.u, self.k
        hinst = k.GetModuleHandleW(None)
        cls_name = "OLULoveWidgetV1"
        self._proc = _WNDPROC(self._wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.style = _CS_DBLCLKS
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hCursor = u.LoadCursorW(0, 32512)
        wc.lpszClassName = cls_name
        if not u.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.windll.kernel32.GetLastError()
            if err not in (0, 1410):
                return False
        ex = _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW | _WS_EX_LAYERED
        hwnd = u.CreateWindowExW(ex, cls_name, "恋爱日志悬浮窗", _WS_POPUP, 0, 0, self.w, self.h, 0, 0, hinst, None)
        if not hwnd:
            return False
        self.hwnd = hwnd
        u.SetTimer(hwnd, 1, 15000, None)
        if self.want_shown:
            self.show()
        return True

    def run(self):
        try:
            if not self._create():
                return
            msg = wt.MSG()
            while self.u.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                self.u.TranslateMessage(ctypes.byref(msg))
                self.u.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        finally:
            self.hwnd = None


# ── module-level controller ──────────────────────────────────
_S = {"store": None, "data_dir": None, "on_open": None, "w": None, "thread": None, "lock": threading.Lock()}


def configure(store, data_dir, on_open=None):
    _S["store"] = store
    _S["data_dir"] = Path(data_dir)
    _S["on_open"] = on_open


def _ensure_thread():
    with _S["lock"]:
        if _S["w"] is not None and _S["thread"] is not None and _S["thread"].is_alive():
            return _S["w"]
        if _S["store"] is None:
            return None
        w = _Widget(_S["store"], _S["data_dir"], on_open=_S["on_open"])
        t = threading.Thread(target=w.run, name="olu-widget", daemon=True)
        _S["w"] = w
        _S["thread"] = t
        t.start()
        return w


def apply(enabled: bool) -> bool:
    """Show or hide the floating widget. Safe to call from any thread."""
    try:
        if enabled:
            w = _ensure_thread()
            if w is None:
                return False
            w.want_shown = True
            deadline = time.time() + 3.0
            while time.time() < deadline and not w.hwnd:
                time.sleep(0.02)
            if not w.hwnd:
                return False
            w.u.PostMessageW(w.hwnd, _WM_APP + 1, 1, 0)
            return True
        w = _S["w"]
        if w is not None:
            w.want_shown = False
            if w.hwnd:
                w.u.PostMessageW(w.hwnd, _WM_APP + 1, 0, 0)
        return True
    except Exception:
        return False


def start(store, data_dir, on_open=None) -> bool:
    configure(store, data_dir, on_open=on_open)
    return apply(True)


def refresh():
    w = _S["w"]
    if w is not None and w.hwnd:
        try:
            w.u.PostMessageW(w.hwnd, _WM_APP + 1, 2, 0)
        except Exception:
            pass


def stop():
    try:
        w, t = _S["w"], _S["thread"]
        if w is not None and w.hwnd:
            w.u.PostMessageW(w.hwnd, _WM_APP + 2, 0, 0)
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
    except Exception:
        pass
    _S.update({"w": None, "thread": None})
