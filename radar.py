"""The car radar: only the cars, drawn straight on top of the game without a box around them."""
import ctypes
import threading
import traceback
from ctypes import wintypes

import numpy as np

# Seen from above, in metres. Your car is yellow and never moves.
COLOURS = {"front": (195, 206, 216), "safe": (62, 207, 142), "close": (255, 154, 46), "here": (255, 77, 77)}
YOU, DARK, LIGHT, RED = (255, 216, 74), (10, 18, 26), (247, 250, 252), (255, 60, 60)
LEFT, TOP, WIDTH, HEIGHT = -13.33, -17.0, 26.66, 40.0
CAR = (2.0, 5.2)                                    # width and length

user32, gdi32, kernel32 = (ctypes.WinDLL(name, use_last_error=True) for name in ("user32", "gdi32", "kernel32"))
_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_H, _I, _U, _P = wintypes.HANDLE, ctypes.c_int, wintypes.UINT, ctypes.c_void_p


class _Class(ctypes.Structure):
    _fields_ = [("style", _U), ("proc", _PROC), ("a", _I), ("b", _I), ("instance", _H), ("icon", _H), ("cursor", _H),
                ("brush", _H), ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


class _Header(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("rest", wintypes.DWORD * 6)]


for _f, _args, _result in (
        (user32.DefWindowProcW, [_H, _U, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t),
        (user32.RegisterClassW, [ctypes.POINTER(_Class)], wintypes.ATOM), (user32.LoadCursorW, [_H, _P], _H),
        (user32.CreateWindowExW, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, _I, _I, _I, _I, _H, _H, _H, _P], _H),
        (user32.SetWindowPos, [_H, _H, _I, _I, _I, _I, _U], wintypes.BOOL), (user32.ShowWindow, [_H, _I], wintypes.BOOL),
        (user32.SetTimer, [_H, ctypes.c_size_t, _U, _P], ctypes.c_size_t), (user32.KillTimer, [_H, ctypes.c_size_t], wintypes.BOOL),
        (user32.PostMessageW, [_H, _U, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
        (user32.GetMessageW, [_P, _H, _U, _U], _I), (user32.DispatchMessageW, [_P], ctypes.c_ssize_t),
        (user32.ClientToScreen, [_H, _P], wintypes.BOOL), (user32.GetWindowRect, [_H, _P], wintypes.BOOL), (user32.SetCapture, [_H], _H),
        (user32.MonitorFromPoint, [wintypes.POINT, wintypes.DWORD], _H),
        (user32.UpdateLayeredWindow, [_H, _H, _P, _P, _H, _P, wintypes.DWORD, _P, wintypes.DWORD], wintypes.BOOL),
        (gdi32.CreateCompatibleDC, [_H], _H), (gdi32.CreateDIBSection, [_H, _P, _U, _P, _H, wintypes.DWORD], _H),
        (gdi32.SelectObject, [_H, _H], _H), (gdi32.DeleteObject, [_H], wintypes.BOOL), (gdi32.DeleteDC, [_H], wintypes.BOOL),
        (kernel32.GetModuleHandleW, [wintypes.LPCWSTR], _H)):
    _f.argtypes, _f.restype = _args, _result


class Picture:
    """A picture with see-through parts that Windows can put on the screen as it is."""

    def __init__(self, width, height):
        import clr
        clr.AddReference("System.Drawing")
        from System import IntPtr
        from System.Drawing import Bitmap, FontFamily, Graphics
        from System.Drawing.Drawing2D import SmoothingMode
        from System.Drawing.Imaging import PixelFormat
        bits = _P()
        head = _Header(ctypes.sizeof(_Header), width, -height, 1, 32)
        self.size = width, height
        self.dc = gdi32.CreateCompatibleDC(None)
        self.dib = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        self.before = gdi32.SelectObject(self.dc, self.dib)
        self.bitmap = Bitmap(width, height, 4 * width, PixelFormat.Format32bppPArgb, IntPtr(bits.value))
        self.pixels = np.ctypeslib.as_array((ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)).reshape(height, width, 4)
        self.pen = Graphics.FromImage(self.bitmap)
        self.pen.SmoothingMode = SmoothingMode.AntiAlias
        self.pen.ScaleTransform(width / WIDTH, height / HEIGHT)
        self.pen.TranslateTransform(-LEFT, -TOP)
        have = {family.Name for family in FontFamily.Families}
        self.font = FontFamily("Bahnschrift" if "Bahnschrift" in have else "Segoe UI")

    def close(self):
        self.pen.Dispose()
        self.bitmap.Dispose()
        gdi32.SelectObject(self.dc, self.before)
        gdi32.DeleteObject(self.dib)
        gdi32.DeleteDC(self.dc)

    def draw(self, cars, words=(), panel=False):
        """cars: [(metres right, metres ahead, colour, text)]. words: lines to read. panel: a faint box, for when you have to find it."""
        from System.Drawing import Color
        self.pen.Clear(Color.FromArgb(1, 0, 0, 0))          # you can't see this, but the mouse can still grab it
        if panel:
            self._fill(self._box(LEFT + 0.4, TOP + 0.4, WIDTH - 0.8, HEIGHT - 0.8, 1.6), DARK, 120)
        for side in (-1, 1):
            if any(colour == "here" and 1.2 < side * right and abs(ahead) < 4.8 for right, ahead, colour, _ in cars):
                self._glow(side)
        for right, ahead, colour, text in cars:
            self._car(right, -ahead, COLOURS[colour])
            if text:
                self._text(text, right + (-3.4 if right > 6 else 3.4), -ahead, 2.7)
        self._car(0, 0, YOU)
        for line, y in words:
            self._text(line, 0, y, 2.5)

    def _box(self, x, y, width, height, corner):
        from System.Drawing.Drawing2D import GraphicsPath
        path, d = GraphicsPath(), 2 * corner
        for cx, cy, angle in ((x, y, 180), (x + width - d, y, 270), (x + width - d, y + height - d, 0), (x, y + height - d, 90)):
            path.AddArc(float(cx), float(cy), float(d), float(d), float(angle), 90.0)
        path.CloseFigure()
        return path

    def _fill(self, path, colour, alpha):
        from System.Drawing import Color, SolidBrush
        brush = SolidBrush(Color.FromArgb(alpha, *colour))
        self.pen.FillPath(brush, path)
        brush.Dispose()
        path.Dispose()

    def _car(self, x, y, colour):
        width, length = CAR
        edge = 0.3                                          # a thin dark edge, so it stands out on light tarmac too
        self._fill(self._box(x - width / 2 - edge, y - length / 2 - edge, width + 2 * edge, length + 2 * edge, 0.8), DARK, 130)
        self._fill(self._box(x - width / 2, y - length / 2, width, length, 0.6), colour, 225)

    def _glow(self, side):
        """Red next to you that fades out, so it has no edges."""
        from System import Array
        from System.Drawing import Color
        from System.Drawing.Drawing2D import GraphicsPath, PathGradientBrush
        path = GraphicsPath()
        path.AddEllipse(float(side * 6.6 - 6.2), -8.5, 12.4, 17.0)
        brush = PathGradientBrush(path)
        brush.CenterColor = Color.FromArgb(150, *RED)
        brush.SurroundColors = Array[Color]([Color.FromArgb(0, *RED)])
        self.pen.FillPath(brush, path)
        brush.Dispose()
        path.Dispose()

    def _text(self, text, x, y, size):
        from System.Drawing import Color, Pen, PointF, StringAlignment, StringFormat
        from System.Drawing.Drawing2D import GraphicsPath, LineJoin
        middle, path = StringFormat(), GraphicsPath()
        middle.Alignment = middle.LineAlignment = StringAlignment.Center
        path.AddString(text, self.font, 1, float(size), PointF(float(x), float(y)), middle)
        edge = Pen(Color.FromArgb(170, *DARK), 0.7)
        edge.LineJoin = LineJoin.Round
        self.pen.DrawPath(edge, path)
        edge.Dispose()
        middle.Dispose()
        self._fill(path, LIGHT, 240)


class Radar:
    """Its own small window, on its own thread. look() tells what to show, moved(x, y) is called when you've dragged it."""

    def __init__(self, title, look, moved):
        self.title, self.look, self.moved = title, look, moved
        self.size, self.shown, self.picture, self.drawn, self.at = (200, 300), False, None, None, {}
        self.grip = None                                    # where on the radar you hold it
        self.handle, ready = None, threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(5)

    def show(self, at, size):
        """at: the left top corner, or None for the usual place."""
        zoom = user32.GetDpiForSystem() / 96
        self.size = tuple(round(n * zoom) for n in size)
        if not at or not user32.MonitorFromPoint(wintypes.POINT(int(at[0]) + 40, int(at[1]) + 20), 0):      # that screen is gone
            at = user32.GetSystemMetrics(0) - round(310 * zoom), user32.GetSystemMetrics(1) // 3
        self.shown = True
        user32.SetWindowPos(self.handle, -1, int(at[0]), int(at[1]), 0, 0, 0x11)      # on top, without taking the focus
        user32.PostMessageW(self.handle, 0x8001, 1, 0)

    def hide(self):
        self.shown = False
        user32.PostMessageW(self.handle, 0x8001, 0, 0)

    def destroy(self):
        user32.PostMessageW(self.handle, 0x10, 0, 0)

    def _run(self, ready):
        self.proc = _PROC(self._message)                    # kept, or Python would throw it away
        instance = kernel32.GetModuleHandleW(None)
        name = f"RaceEngineerRadar{id(self)}"
        user32.RegisterClassW(ctypes.byref(_Class(0, self.proc, 0, 0, instance, None, user32.LoadCursorW(None, 32646), None, None, name)))
        # Layered, on top, not in the taskbar, and a click on it doesn't take the focus away from the game.
        self.handle = user32.CreateWindowExW(0x80000 | 0x8 | 0x80 | 0x8000000, name, self.title, 0x80000000, 0, 0, 10, 10, None, None, instance, None)
        ready.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(message))

    def _message(self, handle, message, wide, long):
        try:
            if message == 0x113:                            # the timer
                self.refresh()
                return 0
            if message == 0x8001:
                self.drawn = None
                if wide and self.shown:
                    self.refresh()
                    user32.SetTimer(handle, 1, 33, None)
                    user32.ShowWindow(handle, 4)
                else:
                    user32.KillTimer(handle, 1)
                    user32.ShowWindow(handle, 0)
                return 0
            if message == 0x21:                             # a click: take it, but leave the focus with the game
                return 3
            if message in (0x200, 0x201, 0x202):
                self._mouse(handle, message, ctypes.c_short(long & 0xffff).value, ctypes.c_short(long >> 16 & 0xffff).value)
                return 0
            if message == 0x215:                            # something else took the mouse
                self.grip = None
            if message == 0x2:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            traceback.print_exc()
        return user32.DefWindowProcW(handle, message, wide, long)

    def _mouse(self, handle, message, x, y):
        if message == 0x201:
            self.grip = x, y
            user32.SetCapture(handle)
        elif self.grip:
            spot = wintypes.POINT(x, y)
            user32.ClientToScreen(handle, ctypes.byref(spot))
            user32.SetWindowPos(handle, None, spot.x - self.grip[0], spot.y - self.grip[1], 0, 0, 0x15)
            if message == 0x202:
                self.grip = None
                user32.ReleaseCapture()
                now = wintypes.RECT()
                user32.GetWindowRect(handle, ctypes.byref(now))
                self.moved(now.left, now.top)

    def refresh(self):
        """Draw it again if something changed."""
        state, cars = self.look(), []
        for who, right, ahead, colour, text in state["cars"]:
            old = self.at.get(who, (right, ahead))          # glide there, the game only tells 20 times a second
            near = abs(right - old[0]) + abs(ahead - old[1]) < 6
            spot = tuple(round(b + (a - b) * 0.5, 2) if near else a for a, b in zip((right, ahead), old))
            cars.append((who, (*spot, colour, text)))
        self.at = {who: car[:2] for who, car in cars}
        words = (("No radar", -11), ("in this game", -7.8)) if state["blind"] else () if state["live"] else \
            (("Drag me where", -11), ("you like", -7.8), ("I show who's", 8), ("around you", 11.2))
        picture = [car for _, car in cars], words, bool(words or self.grip)
        if (self.size, picture) == self.drawn:
            return
        if not self.picture or self.picture.size != self.size:
            if self.picture:
                self.picture.close()
            self.picture = Picture(*self.size)
        self.picture.draw(*picture)
        self.picture.pen.Flush()
        size, start = wintypes.SIZE(*self.size), wintypes.POINT(0, 0)
        blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)          # use how see-through each dot is
        user32.UpdateLayeredWindow(self.handle, None, None, ctypes.byref(size), self.picture.dc, ctypes.byref(start), 0, blend, 2)
        self.drawn = self.size, picture
