"""The car radar: only the cars, the rest see-through, and you can drag it."""
import ctypes
import time
import unittest
from ctypes import wintypes

from radar import HEIGHT, LEFT, TOP, WIDTH, Picture, Radar, user32

SIZE = 200, 300


class RadarTest(unittest.TestCase):
    def draw(self, *what):
        picture = Picture(*SIZE)
        self.addCleanup(picture.close)
        picture.draw(*what)
        picture.pen.Flush()
        return picture.pixels.copy()

    def dot(self, pixels, right, ahead):
        """(red, green, blue, how solid) at this many metres from you."""
        blue, green, red, solid = pixels[round((-ahead - TOP) / HEIGHT * SIZE[1]), round((right - LEFT) / WIDTH * SIZE[0])].tolist()
        return red, green, blue, solid

    def test_only_the_cars(self):
        alone = self.draw([])
        self.assertGreater(self.dot(alone, 0, 0)[3], 200)
        self.assertEqual([self.dot(alone, *spot)[3] for spot in ((-12, 15), (12, 15), (-12, -21), (12, -21), (-6, 0), (6, 0), (0, -10))], [1] * 7)
        self.assertGreater((alone[:, :, 3] <= 1).mean(), 0.97)                      # nothing to see, but the mouse can grab it
        self.assertEqual(alone[:, :, 3].min(), 1)

    def test_colours(self):
        for colour, strongest in (("safe", 1), ("here", 0)):
            seen = self.dot(self.draw([(0.0, -10.0, colour, "")]), 0, -10)
            self.assertEqual(seen.index(max(seen[:3])), strongest)
        red, green, blue, _ = self.dot(self.draw([(0.0, -10.0, "close", "")]), 0, -10)
        self.assertTrue(red > green > blue)

    def test_glow_on_the_right_side(self):
        for side in (-1, 1):
            pixels = self.draw([(side * 3.0, 0.0, "here", "")])
            self.assertGreater(self.dot(pixels, side * 7, 0)[3], 60)
            self.assertEqual((self.dot(pixels, -side * 7, 0)[3], self.dot(pixels, side * 12.9, 0)[3]), (1, 1))      # and it has no edge

    def test_text_next_to_the_car(self):
        with_text, without = (self.draw([(0.0, -10.0, "safe", text)])[:, :, 3] > 1 for text in ("0.9", ""))
        self.assertGreater((with_text & ~without).sum(), 100)

    def test_drag(self):
        """With messages to a window that isn't shown, so nothing appears on your screen."""
        moved, state = [], {"live": False, "blind": False, "cars": []}
        radar = Radar("Radar test", lambda: state, lambda x, y: moved.append((x, y)))
        self.addCleanup(radar.destroy)
        style = user32.GetWindowLongW(radar.handle, -20)
        self.assertEqual([bool(style & bit) for bit in (0x8, 0x80, 0x80000, 0x8000000, 0x20)], [True, True, True, True, False])
        send = lambda message, x, y: user32.SendMessageW(wintypes.HWND(radar.handle), message, 0, wintypes.LPARAM((y & 0xffff) << 16 | (x & 0xffff)))
        at = wintypes.RECT()
        user32.GetWindowRect(radar.handle, ctypes.byref(at))
        send(0x201, 50, 60)
        send(0x200, 80, 70)                                                         # 30 to the right, 10 down
        send(0x202, 50, 60)                                                         # the radar came along, so the mouse is at the same spot on it
        self.assertEqual(moved, [(at.left + 30, at.top + 10)])
        send(0x200, 90, 90)                                                         # no longer held
        self.assertEqual(len(moved), 1)
        self.assertEqual(user32.SendMessageW(wintypes.HWND(radar.handle), 0x21, 0, 0), 3)       # a click leaves the focus with the game
        radar.refresh()
        self.assertEqual(radar.drawn[1][0], [])
        self.assertTrue(radar.drawn[1][2])                                          # easy to find while you wait
        state.update(live=True, cars=[("7", 0.0, -10.0, "here", "0.2")])
        radar.refresh()
        self.assertEqual(radar.drawn[1], ([(0.0, -10.0, "here", "0.2")], (), False))
        state["cars"] = [("7", 0.0, -8.0, "here", "0.2")]
        radar.refresh()
        self.assertEqual(radar.drawn[1][0][0][1], -9.0)                             # glides
        self.assertFalse(user32.IsWindowVisible(radar.handle))


if __name__ == "__main__":
    unittest.main()