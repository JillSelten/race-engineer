"""The phone's side: who gets to see what. Everything stays on this PC (127.0.0.1)."""
import contextlib
import copy
import io
import json
import re
import socket
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import main
import settings
import sim
from accounts import Accounts
from phone import scan_code
from review import Recorder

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
