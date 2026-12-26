"""The phone's side: who gets to see what. Everything stays on this PC (127.0.0.1)."""
import contextlib
import copy
import io
import json
import re
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

import main
import settings
import sim
from accounts import Accounts
from phone import scan_code
from review import Recorder
from station import RATE, Beacon, Station
from telemetry import F1Decoder

CFG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))


class NoGame:
    id, problem = "ac", ""
    samples = []

    def stop(self):
        pass


def drive(folder, laps=4):
    """Put a real review on disk, made by the same recorder as in the app."""
    recorder = Recorder(folder)
    recorder.session = {"id": "20261225-201400-000001", "started": "2026-12-25T20:14:00", "game": "F1", "track": "Spa", "kind": "race",
                        "length": 7004.0, "start_position": 9, "demo": False, "laps": [], "map": []}
    for number, mistakes in enumerate(sim.DEMO_LAPS[:laps], 1):
        lap = sim.make_lap(mistakes)
        steps = [int(i * (len(lap["t"]) - 1) / 500) for i in range(501)]
        recorder.session["laps"].append({
            "lap": number, "ms": round(float(lap["t"][-1])), "note": "", "position": 9 - number, "tyre": "soft",
            "t": [round(float(lap["t"][i])) for i in steps], "v": [round(float(lap["speed"][i])) for i in steps],
            "th": [0] * 501, "br": [0] * 501})
    recorder._save()
    return recorder.session["id"]


class PhoneTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        cfg = copy.deepcopy(CFG)
        cfg["claude"] = False
        cfg["phone_server"] = {"host": "127.0.0.1", "port": 0}
        self.accounts = Accounts(folder.name)
        silent = mock.patch("voice.Speaker._load")                      # these tests don't need the real voice
        silent.start()
        self.addCleanup(silent.stop)
        self.app = main.App(cfg, None, NoGame(), self.accounts)
        self.api = main.Api(self.app)
        self.addCleanup(self.app.sign_out)
        self.driver = self.accounts.create("Max", "test-pass", {})
        self.session = drive(self.accounts.folder(self.driver) / "sessions")
        self.app.sign_in(self.driver)

    def get(self, path, method="GET"):
        """(status, body, headers)"""
        ask = urllib.request.Request(f"http://127.0.0.1:{self.app.phone.server.server_address[1]}{path}", method=method)
        try:
            with urllib.request.urlopen(ask, timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def json(self, what, key=None):
        status, body, _ = self.get(f"/{key or self.app.cfg['phone_key']}/{what}")
        return json.loads(body) if status == 200 else status

    def test_off_until_you_turn_it_on(self):
        self.assertFalse(CFG["phone"])
        self.assertIsNone(self.app.phone.server)
        self.assertIsNone(self.api.settings()["phone"])
        self.api.change("phone", True)
        self.assertRegex(self.app.cfg["phone_key"], "^[0-9a-f]{16}$")
        self.assertEqual(self.accounts.profile(self.driver)[1]["phone_key"], self.app.cfg["phone_key"])      # the same code tomorrow
        port = self.app.phone.server.server_address[1]
        self.api.change("phone", False)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), 1).close()

    def test_sees_results_and_advice(self):
        self.api.change("phone", True)
        state = self.json("state")
        self.assertEqual((state["driver"], state["review"][1]), ("Max", self.session))
        self.assertIn("tips", state["style"])
        self.assertEqual(self.json("reviews"), [[self.session, "Spa, race, 25 Dec 20:14"]])
        everything = self.json(f"review?session={self.session}&lap=race")
        self.assertEqual(len(everything["laps"]), 4)
        self.assertTrue(everything["sections"])
        self.assertEqual(self.json(f"review?session={self.session}&lap=2")["choice"], "2")
        advice = self.json("advice")
        self.assertEqual(advice["title"], "Spa, race, 25 Dec 20:14")
        self.assertRegex(advice["text"], r"^You lose the most in corner \d")
        self.assertIsInstance(self.json("records"), list)
        self.assertEqual(self.api.state(0)["phone"], True)              # and the PC can tell it works

    def test_nothing_without_the_key(self):
        self.api.change("phone", True)
        key = self.app.cfg["phone_key"]
        for what in ("state", "reviews", "records", "advice", f"review?session={self.session}"):
            for wrong in ("0" * 16, key[:-1] + ("0" if key[-1] != "0" else "1")):
                self.assertEqual(self.json(what, wrong), 404, what)
            for path in (f"/{what}", f"//{what}", f"/{key[:-1]}/{what}", f"/{key.upper()}x/{what}", f"/{key}/../{what}", f"/{key}//{what}"):
                self.assertEqual(self.get(path)[0], 404, path)
        self.assertIsNone(self.app.phone.seen)
        self.assertEqual(self.get("/")[0], 404)

    def test_can_only_look(self):
        self.api.change("phone", True)
        key = self.app.cfg["phone_key"]
        before = copy.deepcopy(self.app.cfg)
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertEqual(self.get(f"/{key}/state", method)[0], 501)
        for what in ("settings", "change?name=phone&value=false", "drivers", "ask?text=hi", "look", "profile.json", "ui.html", "app.ico"):
            self.assertEqual(self.json(what), 404, what)
        for session in ("../../profile", "..%2F..%2Fprofile", "profile", "", "C:%5CWindows%5Cwin.ini", "-"):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertIsNone(self.json(f"review?session={session}"), session)
        self.assertEqual(self.app.cfg, before)
        for what in ("state", "reviews", "records", "advice"):
            body = self.get(f"/{key}/{what}")[1].decode()
            for secret in (key, "password", "salt", "phone_key", self.driver):
                self.assertNotIn(secret, body, what)

    def test_the_page(self):
        self.api.change("phone", True)
        status, body, headers = self.get(f"/{'0' * 16}/")               # an old key still gets the page, which then says so
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertTrue(re.search(r"<html data-phone ", page) and 'name="viewport"' in page and "app.webmanifest" in page)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Python", headers["Server"])
        self.assertTrue(self.get(f"/{'0' * 16}/icon.png")[1].startswith(b"\x89PNG"))
        self.assertEqual(json.loads(self.get(f"/{'0' * 16}/app.webmanifest")[1])["name"], "Race Engineer")

    def test_a_new_code_shuts_the_old_one_out(self):
        self.api.change("phone", True)
        old = self.app.cfg["phone_key"]
        self.api.new_phone_code()
        self.assertEqual((self.json("state", old), self.json("state")["driver"]), (404, "Max"))
        self.assertEqual(self.accounts.profile(self.driver)[1]["phone_key"], self.app.cfg["phone_key"])

    def test_other_drivers(self):
        self.api.change("phone", True)
        mine = self.app.cfg["phone_key"]
        self.app.sign_out()
        self.assertIsNone(self.app.phone.server)
        other = self.accounts.create("Lando", "test-pass", {})
        self.app.sign_in(other)
        self.assertIsNone(self.app.phone.server)                        # Lando didn't ask for it
        self.api.change("phone", True)
        self.assertNotEqual(self.app.cfg["phone_key"], mine)
        self.assertEqual((self.json("state", mine), self.json("state")["driver"], self.json("reviews")), (404, "Lando", []))
        self.assertIsNone(self.json("advice"))
        self.app.sign_in(self.driver)
        self.assertEqual(self.json("state", mine)["driver"], "Max")

    def test_someone_signs_in_while_it_looks(self):
        self.api.change("phone", True)
        key, other = self.app.cfg["phone_key"], self.accounts.create("Lando", "test-pass", {})
        self.app.reviews = lambda: self.app.sign_in(other) or [("1", "Lando's")]
        self.assertEqual(self.app.phone.look(key, "reviews", {}), (False, None))

    def test_port_in_use(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            self.app.cfg["phone_server"]["port"] = port = busy.getsockname()[1]
            with contextlib.redirect_stdout(io.StringIO()):
                self.api.change("phone", True)
            self.assertIn(str(port), self.api.state(0)["phone"])
            self.assertIsNone(self.api.settings()["phone"])
        self.api.change("phone", False)
        self.api.change("phone", True)
        self.assertEqual(self.json("state")["driver"], "Max")

    def listen(self, path, seconds):
        """What a player gets in the first few seconds, and when it got each part."""
        got, start = [], time.monotonic()
        with socket.create_connection(("127.0.0.1", self.app.phone.server.server_address[1]), 5) as s:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nIcy-MetaData: 1\r\n\r\n".encode())
            s.settimeout(0.5)
            while time.monotonic() - start < seconds:
                try:
                    data = s.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    break
                got.append((time.monotonic() - start, data))
        head, _, body = b"".join(d for _, d in got).partition(b"\r\n\r\n")
        return head.decode(), body, got

    def test_radio_for_the_xbox(self):
        self.app.speaker.say = mock.Mock()
        self.assertFalse(CFG["station"])
        self.api.change("station", True)
        self.assertIsNone(self.app.phone.server)                        # only for who plays on a console
        self.api.change("console", True)
        with mock.patch("main.my_address", return_value="192.168.1.20"):
            said = self.api.settings()
        self.assertEqual((said["station"], said["phone"]), ("http://192.168.1.20:0/radio", None))
        self.assertIs(self.api.state(0)["station"], False)
        tone = np.sin(np.arange(RATE // 2) / 5).astype("float32") * 0.5

        def talk():
            while not self.app.speaker.station.listeners:
                time.sleep(0.01)
            self.on_air = self.api.state(0)["station"]
            time.sleep(0.3)
            self.app.speaker.station.put(tone)
        threading.Thread(target=talk, daemon=True).start()
        head, body, _ = self.listen("/radio", 1.8)
        self.assertTrue(head.startswith("HTTP/1.0 200") and "audio/wav" in head and "Content-Length" not in head, head)
        self.assertEqual((body[:4], body[8:16], struct.unpack_from("<HHI", body, 20)), (b"RIFF", b"WAVEfmt ", (1, 1, RATE)))
        sound = np.frombuffer(body[44:len(body) // 2 * 2], "<i2") / 32767
        begin = int(np.argmax(np.abs(sound) > 0.01))
        self.assertLess(np.abs(sound[begin:begin + len(tone) - 9] - tone[1:len(tone) - 8]).max(), 0.02)      # all of it, in one piece
        self.assertFalse(sound[begin + len(tone):].any())               # and then silence
        self.assertAlmostEqual(len(sound) / RATE, 1.8 + 0.5, delta=0.3)
        self.assertIs(self.on_air, True)
        self.assertEqual([c.args[0] for c in self.app.speaker.say.call_args_list], ["Radio check. I'm with you."])
        self.listen("/radio", 0.2)
        self.assertEqual(self.app.speaker.say.call_count, 1)            # a player that calls twice hears it once
        self.app.speaker.station.put(tone)                              # nobody left, and that's fine
        for path in (f"/{'0' * 16}/", f"/{'0' * 16}/icon.png", "/radio/", "/Radio", "/"):
            self.assertEqual(self.get(path)[0], 404, path)              # the phone is still off
        self.api.change("station", False)
        self.assertIsNone(self.app.phone.server)

    def test_an_xbox_can_find_it(self):
        self.api.change("phone", True)
        port = self.app.phone.server.server_address[1]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as xbox:
            xbox.settimeout(0.4)

            def ask(text=Beacon.ASK):
                xbox.sendto(text, ("127.0.0.1", port))
                try:
                    return xbox.recvfrom(100)[0]
                except OSError:                                         # nobody there
                    return None
            self.assertIsNone(ask())                                    # only while the radio is on
            self.api.change("console", True)
            self.api.change("station", True)
            self.assertEqual(ask(), b"race-engineer %d" % port)
            self.assertIsNone(ask(b"who are you?"))
            self.assertIsNone(ask(b"x" * 5000))
            self.assertEqual(ask(), b"race-engineer %d" % port)
            self.api.change("station", False)
            self.assertIsNone(ask())
            self.api.change("station", True)
            self.assertEqual(ask(), b"race-engineer %d" % port)
            self.app.sign_out()
            self.assertIsNone(ask())

    def test_radio_stops_when_you_turn_it_off(self):
        self.app.speaker.say = mock.Mock()
        self.api.change("console", True)
        self.api.change("station", True)
        self.api.change("phone", True)                                  # so the door stays open
        threading.Timer(0.4, self.api.change, ("station", False)).start()
        start = time.monotonic()
        self.listen("/radio", 5)
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(self.get("/radio")[0], 404)
        self.assertEqual(self.json("state")["driver"], "Max")

    def test_listen_on_the_phone(self):
        self.app.speaker.say = mock.Mock()
        self.api.change("phone", True)
        key = self.app.cfg["phone_key"]
        self.assertEqual((self.get("/radio")[0], self.get(f"/{'0' * 16}/listen")[0]), (404, 404))
        head, body, _ = self.listen(f"/{key}/listen", 0.8)
        self.assertIn("200", head[:15])
        self.assertAlmostEqual(len(body) / 2 / RATE, 0.8, delta=0.25)
        self.app.speaker.say.assert_not_called()
        threading.Timer(0.3, self.api.new_phone_code).start()           # the old code stops working halfway
        start = time.monotonic()
        self.listen(f"/{key}/listen", 5)
        self.assertLess(time.monotonic() - start, 2)

    def test_engineer_on_the_radio_only(self):
        """With the volume off, the whole message still goes out, at the speed of a real speaker."""
        speaker, sent = self.app.speaker, []
        self.app.cfg["voice"]["volume"] = 0.0
        words = np.full(RATE, 0.25, "float32")
        speaker._can_speak = lambda: True
        speaker.synthesize = lambda sentence: (words, RATE)
        speaker.say("Box, box.")                                        # nobody can hear it
        speaker.queue.join()
        on = threading.Event()
        player = threading.Thread(target=speaker.station.play, args=(sent.append, lambda: not on.is_set()), daemon=True)
        player.start()
        time.sleep(0.1)
        start = time.monotonic()
        speaker.say("Box, box.")
        speaker.queue.join()
        took = time.monotonic() - start
        time.sleep(0.4)
        on.set()
        player.join(2)
        sound = np.frombuffer(b"".join(sent), "<i2")
        self.assertEqual(np.count_nonzero(np.abs(sound - 8191) < 3) // 100, RATE // 100)
        self.assertTrue(0.9 < took < 2.2, took)
        self.assertEqual(speaker.station.listeners, [])

    def test_player_that_went_away(self):
        station = Station()
        station.play(mock.Mock(side_effect=ConnectionResetError), lambda: True)
        self.assertEqual(station.listeners, [])

    def test_talk_button_on_a_console(self):
        self.assertFalse(self.app.console_button())
        self.app.f1 = SimpleNamespace(decoder=F1Decoder(), listen=mock.Mock(), poll=mock.Mock(return_value=None))
        d = self.app.f1.decoder
        for fmt in (2024, 2025, 2026):
            press = lambda bits: [d.feed(p) for p in sim.packets(fmt=fmt, event=(b"BUTN", struct.pack("<I", bits)))]
            self.app.cfg["console"] = True
            press(0x00100000 | 1)
            self.assertTrue(self.app.console_button(), fmt)
            self.assertTrue(self.app.talk_pressed())
            press(0x00200000 | 1)                                       # another one
            self.assertFalse(self.app.console_button(), fmt)
            press(0x00100000)
            self.app.cfg["console"] = False                             # on a PC you choose the button in the app
            self.assertFalse(self.app.console_button(), fmt)
        self.app.cfg["console"] = True
        d.action_at = time.monotonic() - 16                             # it got lost that you let go
        self.assertFalse(self.app.console_button())

    def test_settings(self):
        cfg = copy.deepcopy(CFG)
        for bad in ("../x", "ABCDEF0123456789", "123", None, 5):
            with self.assertRaises((ValueError, TypeError)):
                settings.change(cfg, "phone_key", bad)
        self.assertNotIn("phone_server", settings.personal(cfg))

    def test_scan_code(self):
        size, path = scan_code("http://192.168.178.123:8720/0123456789abcdef/")
        self.assertEqual(size, 33 + 8)
        squares = {tuple(map(int, xy)) for xy in re.findall(r"M(\d+) (\d+)h1v1h-1z", path)}
        self.assertTrue({(4, 4), (36, 4), (4, 36), (10, 10)} <= squares)                 # the big corners
        self.assertFalse([s for s in squares if min(s) < 4 or max(s) > 36])             # with nothing around them


if __name__ == "__main__":
    unittest.main()
