"""Transparent, click-through Win32 GDI+ layered battery HUD for DJI Goggles N3."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
gdiplus = ctypes.windll.gdiplus

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 2
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_APP = 0x8000
WM_APP_UPDATE = WM_APP + 1


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", wintypes.UINT),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class RectF(ctypes.Structure):
    _fields_ = [
        ("X", ctypes.c_float),
        ("Y", ctypes.c_float),
        ("Width", ctypes.c_float),
        ("Height", ctypes.c_float),
    ]


# Explicit 64-bit safe ctypes signatures
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ULONG_PTR), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p]
gdiplus.GdiplusShutdown.argtypes = [ULONG_PTR]
gdiplus.GdipCreateFromHDC.argtypes = [wintypes.HDC, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, wintypes.DWORD]
gdiplus.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetTextRenderingHint.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipCreateSolidFill.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreatePen1.argtypes = [wintypes.DWORD, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeletePath.argtypes = [ctypes.c_void_p]
gdiplus.GdipAddPathArc.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
gdiplus.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipFillRectangle.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
gdiplus.GdipCreateFontFamilyFromName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteFontFamily.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateFont.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteFont.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateStringFormat.argtypes = [ctypes.c_int, wintypes.WORD, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteStringFormat.argtypes = [ctypes.c_void_p]
gdiplus.GdipSetStringFormatAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetStringFormatLineAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipDrawString.argtypes = [
    ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int,
    ctypes.c_void_p, ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p,
]


def compute_hud_rect(sw: int, sh: int, aspect: str) -> tuple[int, int, int, int, float]:
    """Place HUD inside the bottom-right corner of the captured FFmpeg region."""
    if aspect == "1080p" or (sw == 1920 and sh == 1080):
        ox = max(0, (sw - 1920) // 2)
        oy = max(0, (sh - 1080) // 2)
        cw = min(sw, 1920)
        ch = min(sh, 1080)
        scale = 1.0
    elif aspect == "16:9":
        cw = min(sw, (sh * 16 // 9) & ~1)
        ch = sh
        ox = max(0, (sw - cw) // 2)
        oy = 0
        scale = ch / 1080.0
    else:
        ox, oy, cw, ch = 0, 0, sw, sh
        scale = ch / 1080.0

    w = max(144, round(204 * scale))
    h = max(28, round(38 * scale))
    x = ox + cw - round(22 * scale) - w
    y = oy + ch - round(18 * scale) - h
    return x, y, w, h, scale


def _round_rect_path(x: float, y: float, w: float, h: float, r: float) -> ctypes.c_void_p:
    path = ctypes.c_void_p()
    gdiplus.GdipCreatePath(0, ctypes.byref(path))
    d = max(2.0, min(r * 2.0, w, h))
    gdiplus.GdipAddPathArc(path, x, y, d, d, 180.0, 90.0)
    gdiplus.GdipAddPathArc(path, x + w - d, y, d, d, 270.0, 90.0)
    gdiplus.GdipAddPathArc(path, x + w - d, y + h - d, d, d, 0.0, 90.0)
    gdiplus.GdipAddPathArc(path, x, y + h - d, d, d, 90.0, 90.0)
    gdiplus.GdipClosePathFigure(path)
    return path


class BatteryHud:
    """Thread-safe topmost transparent battery pill rendered via UpdateLayeredWindow."""

    def __init__(self, x: int, y: int, w: int, h: int, scale: float = 1.0) -> None:
        self.x, self.y, self.w, self.h, self.scale = x, y, w, h, scale
        self._pct: int | None = None
        self._chg: int = 0
        self._temp_c: int | None = None
        self._hwnd: wintypes.HWND | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._last_ulw: int = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def update(self, pct: int | None, chg: int = 0, temp_c: int | None = None) -> None:
        with self._lock:
            self._pct = pct
            self._chg = chg
            self._temp_c = temp_c
            hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_APP_UPDATE, 0, 0)

    def close(self) -> None:
        with self._lock:
            hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            self._thread.join(timeout=2.0)

    def _paint(self, hwnd: wintypes.HWND) -> None:
        with self._lock:
            pct = self._pct
            chg = self._chg
            temp_c = self._temp_c

        w, h, s = self.w, self.h, self.scale
        hdc = user32.GetDC(0)
        mem_dc = gdi32.CreateCompatibleDC(hdc)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old_bmp = gdi32.SelectObject(mem_dc, hbmp)

        gfx = ctypes.c_void_p()
        gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(gfx))
        gdiplus.GdipGraphicsClear(gfx, 0x00000000)
        gdiplus.GdipSetSmoothingMode(gfx, 4)
        gdiplus.GdipSetTextRenderingHint(gfx, 4)

        # Translucent stock-style rounded backdrop pill
        bg_path = _round_rect_path(0.5, 0.5, w - 1.0, h - 1.0, 9.0 * s)
        bg_brush = ctypes.c_void_p()
        border_pen = ctypes.c_void_p()
        gdiplus.GdipCreateSolidFill(0xAA101318, ctypes.byref(bg_brush))
        gdiplus.GdipCreatePen1(0x48FFFFFF, max(1.0, s), 2, ctypes.byref(border_pen))
        gdiplus.GdipFillPath(gfx, bg_brush, bg_path)
        gdiplus.GdipDrawPath(gfx, border_pen, bg_path)
        gdiplus.GdipDeleteBrush(bg_brush)
        gdiplus.GdipDeletePen(border_pen)
        gdiplus.GdipDeletePath(bg_path)

        # Battery glyph (rounded outline + terminal nub + proportional fill)
        low = pct is not None and pct <= 15
        shell_col = 0xFFFF6B63 if low else 0xFFFFFFFF
        if pct is None:
            fill_col = 0xFF9AA0A6
        elif pct <= 15:
            fill_col = 0xFFFF3B30
        elif pct <= 25:
            fill_col = 0xFFFFB800
        elif chg == 1:
            fill_col = 0xFF4CD964
        else:
            fill_col = 0xFFF4F6FA

        bx, by = 12.0 * s, 10.0 * s
        bw, bh = 32.0 * s, 18.0 * s
        shell_path = _round_rect_path(bx, by, bw, bh, 3.0 * s)
        shell_pen = ctypes.c_void_p()
        gdiplus.GdipCreatePen1(shell_col, max(1.6, 1.8 * s), 2, ctypes.byref(shell_pen))
        gdiplus.GdipDrawPath(gfx, shell_pen, shell_path)
        gdiplus.GdipDeletePen(shell_pen)
        gdiplus.GdipDeletePath(shell_path)

        nub_brush = ctypes.c_void_p()
        gdiplus.GdipCreateSolidFill(shell_col, ctypes.byref(nub_brush))
        gdiplus.GdipFillRectangle(gfx, nub_brush, bx + bw + 1.0 * s, by + 5.0 * s, 3.0 * s, 8.0 * s)
        gdiplus.GdipDeleteBrush(nub_brush)

        if pct is not None and pct >= 0:
            pad = 3.2 * s
            max_fw = bw - 2.0 * pad
            fw = max_fw * max(0, min(100, pct)) / 100.0
            if pct > 0 and fw < 2.0 * s:
                fw = 2.0 * s
            fill_path = _round_rect_path(bx + pad, by + pad, fw, bh - 2.0 * pad, 1.5 * s)
            fill_brush = ctypes.c_void_p()
            gdiplus.GdipCreateSolidFill(fill_col, ctypes.byref(fill_brush))
            gdiplus.GdipFillPath(gfx, fill_brush, fill_path)
            gdiplus.GdipDeleteBrush(fill_brush)
            gdiplus.GdipDeletePath(fill_path)

        # Crisp percentage text + vertical divider + SoC temp readout
        txt = f"{pct}%" if pct is not None else "--%"
        temp_txt = f"{temp_c}\u00b0C" if temp_c is not None else "--\u00b0C"
        if temp_c is None:
            temp_col = 0xFF9AA0A6
        elif temp_c >= 82:
            temp_col = 0xFFFF3B30
        elif temp_c >= 70:
            temp_col = 0xFFFFB800
        else:
            temp_col = 0xFFD9E4EF

        ff = ctypes.c_void_p()
        font = ctypes.c_void_p()
        sfmt = ctypes.c_void_p()
        tbrush = ctypes.c_void_p()
        cbrush = ctypes.c_void_p()
        div_brush = ctypes.c_void_p()
        gdiplus.GdipCreateFontFamilyFromName("Segoe UI", None, ctypes.byref(ff))
        gdiplus.GdipCreateFont(ff, 15.0 * s, 1, 2, ctypes.byref(font))  # UnitPixel=2, Bold=1
        gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(sfmt))
        gdiplus.GdipSetStringFormatAlign(sfmt, 2)      # Right
        gdiplus.GdipSetStringFormatLineAlign(sfmt, 1)  # Center
        gdiplus.GdipCreateSolidFill(shell_col, ctypes.byref(tbrush))
        rf_bat = RectF(50.0 * s, 1.0 * s, 58.0 * s, float(h))
        gdiplus.GdipDrawString(gfx, txt, -1, font, ctypes.byref(rf_bat), sfmt, tbrush)

        gdiplus.GdipCreateSolidFill(0x3CFFFFFF, ctypes.byref(div_brush))
        gdiplus.GdipFillRectangle(gfx, div_brush, 117.0 * s, 9.0 * s, max(1.0, s), float(h) - 18.0 * s)

        gdiplus.GdipCreateSolidFill(temp_col, ctypes.byref(cbrush))
        rf_tmp = RectF(122.0 * s, 1.0 * s, (w - 134.0 * s), float(h))
        gdiplus.GdipDrawString(gfx, temp_txt, -1, font, ctypes.byref(rf_tmp), sfmt, cbrush)

        gdiplus.GdipDeleteBrush(div_brush)
        gdiplus.GdipDeleteBrush(cbrush)
        gdiplus.GdipDeleteBrush(tbrush)
        gdiplus.GdipDeleteStringFormat(sfmt)
        gdiplus.GdipDeleteFont(font)
        gdiplus.GdipDeleteFontFamily(ff)
        gdiplus.GdipDeleteGraphics(gfx)

        pt_dst = POINT(self.x, self.y)
        pt_src = POINT(0, 0)
        sz = SIZE(w, h)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._last_ulw = int(
            user32.UpdateLayeredWindow(
                hwnd, hdc, ctypes.byref(pt_dst), ctypes.byref(sz),
                mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA,
            )
        )

        gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, hdc)

    def _run(self) -> None:
        token = ULONG_PTR()
        gsi = GdiplusStartupInput(1, None, False, False)
        gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(gsi), None)

        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"N3BatteryHud_{threading.get_ident()}"

        @WNDPROC
        def wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_APP_UPDATE:
                self._paint(hwnd)
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = wndproc
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style, cls_name, "N3 Battery HUD", WS_POPUP,
            self.x, self.y, self.w, self.h,
            None, None, hinst, None,
        )
        with self._lock:
            self._hwnd = hwnd
        if hwnd:
            self._paint(hwnd)
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        self._ready.set()

        msg = wintypes.MSG()
        while hwnd and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        with self._lock:
            self._hwnd = None
        gdiplus.GdiplusShutdown(token)


if __name__ == "__main__":
    import time
    user32.SetProcessDPIAware()
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    rx, ry, rw, rh, sc = compute_hud_rect(sw, sh, "1080p")
    hud = BatteryHud(rx, ry, rw, rh, sc)
    hud.update(98, 0, 56)
    time.sleep(0.2)
    rect = wintypes.RECT()
    assert hud._hwnd and hud._last_ulw != 0
    user32.GetWindowRect(hud._hwnd, ctypes.byref(rect))
    hud.close()
    print(f"n3_hud self-test: OK (screen={sw}x{sh} hud=({rect.left},{rect.top})-{rw}x{rh} ulw=1)")
