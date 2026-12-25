"""The buttons of wheels and controllers, read straight from the device.

The old Windows way in voice.py gets nothing at all from some wheels, like a Logitech G923, and never sees more than 32 buttons.
Xbox controllers only share a part of their buttons here, so those stay with the old way.
"""
import ctypes
import functools
import operator
import struct
import threading
import time
from ctypes import wintypes

DPAD = 32               # the D-pad isn't a button in Windows, so it gets the four numbers after the first 32 buttons
_user32, _kernel32, _hid = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("hid")
_NAME, _INFO, _LAYOUT = 0x20000007, 0x2000000B, 0x20000005      # what to ask Windows about a device
_DESKTOP, _BUTTONS, _HAT = 1, 9, 0x39                           # pages and usages from the USB HID tables
_FINE = 0x110000


class _Listed(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("kind", wintypes.DWORD)]


_user32.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT)]
_kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.HANDLE]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _ask(handle, what, start=b""):
    size = wintypes.UINT(0)
    _user32.GetRawInputDeviceInfoW(handle, what, None, ctypes.byref(size))
    data = ctypes.create_string_buffer(start, size.value * (2 if what == _NAME else 1) or 64)
    _user32.GetRawInputDeviceInfoW(handle, what, data, ctypes.byref(size))
    return data


def connected():
    """{path: (device number, layout)} of every wheel and controller, except those for Xbox. The number is maker and product."""
    many = wintypes.UINT(0)
    _user32.GetRawInputDeviceList(None, ctypes.byref(many), ctypes.sizeof(_Listed))
    found, out = (_Listed * (many.value + 4))(), {}
    many = wintypes.UINT(len(found))
    count = _user32.GetRawInputDeviceList(found, ctypes.byref(many), ctypes.sizeof(_Listed))
    for item in found[:max(0, count)]:
        if item.kind != 2:                              # a mouse or a keyboard
            continue
        _, _, maker, product, _, page, usage = struct.unpack_from("<5I2H", _ask(item.handle, _INFO, struct.pack("<I", 32)))
        if page == _DESKTOP and usage in (4, 5, 8):
            path = _ask(item.handle, _NAME).raw.decode("utf-16-le").rstrip("\0")
            if "IG_" not in path.upper():
                out[path] = maker << 16 | product, _ask(item.handle, _LAYOUT)
    return out


class Reports:
    """Finds the buttons in what one device sends."""

    def __init__(self, layout):
        self.layout = layout
        caps = (wintypes.USHORT * 32)()
        _hid.HidP_GetCaps(layout, caps)
        self.size = caps[2]
        hat, many = ctypes.create_string_buffer(72), wintypes.USHORT(1)
        found = _hid.HidP_GetSpecificValueCaps(0, _DESKTOP, 0, _HAT, hat, ctypes.byref(many), layout) == _FINE and many.value
        self.hat = struct.unpack_from("<2i", hat, 40) if found else None         # its lowest and highest value

    def buttons(self, report):
        """The buttons that are down, one bit each, or None if this report isn't about buttons."""
        used, many, out = (wintypes.USHORT * 256)(), wintypes.ULONG(256), 0
        if _hid.HidP_GetUsages(0, _BUTTONS, 0, used, ctypes.byref(many), self.layout, report, self.size) != _FINE:
            return None
        for number in used[:many.value]:
            out |= 1 << (number - 1 if number <= DPAD else number + 3)
        value = wintypes.ULONG()
        if self.hat and _hid.HidP_GetUsageValue(0, _DESKTOP, 0, _HAT, ctypes.byref(value), self.layout, report, self.size) == _FINE:
            low, high = self.hat
            if low <= value.value <= high:
                out |= 1 << DPAD + (value.value - low) * 4 // (high - low + 1)
        return out


class Pads:
    def __init__(self):
        self.down = {}                                  # path -> [device number, its buttons, None before it has sent anything]
        self.next_look, self.lock = 0.0, threading.Lock()

    def look(self):
        """Start reading what was plugged in. Call this often."""
        with self.lock:
            if time.monotonic() < self.next_look:
                return
            self.next_look = time.monotonic() + 2
            for path, (number, layout) in connected().items():
                if path not in self.down:
                    self.down[path] = [number, None]
                    threading.Thread(target=self._read, args=(path, layout), daemon=True).start()

    def _read(self, path, layout):
        handle = _kernel32.CreateFileW(path, 0x80000000, 3, None, 3, 0, None)       # to read, while the game reads it too
        try:
            reports, got, before = Reports(layout), wintypes.DWORD(), None
            report = ctypes.create_string_buffer(reports.size)
            while _kernel32.ReadFile(handle, report, reports.size, ctypes.byref(got), None) and got.value:
                if report.raw != before:
                    before, buttons = report.raw, reports.buttons(report)
                    if buttons is not None:
                        self.down[path][1] = buttons
        finally:
            _kernel32.CloseHandle(handle)
            del self.down[path]                         # unplugged, or it can't be read right now. look() tries again

    def numbers(self):
        self.look()
        return {number for number, _ in list(self.down.values())}

    def buttons(self, number):
        """The buttons that are down. None if it isn't there, or hasn't sent anything yet."""
        self.look()
        heard = [buttons for n, buttons in list(self.down.values()) if n == number and buttons is not None]
        return functools.reduce(operator.or_, heard) if heard else None
