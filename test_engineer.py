"""Run: python -m unittest"""
import ctypes
import json
import contextlib
import hashlib
import io
import mmap
import os
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import settings
import updates
from accounts import Accounts
from brain import local_answer, tyre_request
from coach import Coach, advice
from engineer import Engineer, lap_time
from language import GAME_PHRASES, HEARD, ORDER, keywords, spoken, translate
from main import PREVIEW
from review import Recorder, brief, review
from sim import CAR_SETUP, at_time, driving, make_lap, packets
from style import Style, summary
from telemetry import ACGraphics, ACPhysics, ACSource, ACStatic, F1Decoder, Point
from voice import binding_name, voices_for

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))


def snap(**kw):
    d = F1Decoder()
    for p in packets(**kw):
        d.feed(p)
    return d.snapshot()


class Race:
    """Feeds telemetry states to an engineer, one second apart, and collects what it says."""
    def __init__(self):
        self.eng, self.now, self.heard = Engineer(CFG), 0.0, []

    def step(self, seconds=2, **kw):
        for _ in range(seconds):
            self.now += 1
            self.heard += [c.text for c in self.eng.update(snap(**kw), self.now)]
        return self

    def said(self, text):
        return sum(text.lower() in h.lower() for h in self.heard)


class F1Test(unittest.TestCase):
    def test_every_format_decodes_the_same(self):
        for fmt in (2024, 2025, 2026):
            with self.subTest(fmt=fmt):
                s = snap(fmt=fmt, lap=3, fraction=0.5, position=5, fuel=12.5, wear=30, wing=20, rain_in=7,
                         last_ms=83456)
                self.assertEqual((s.lap, s.position, s.cars, s.track), (3, 5, 20, "Monza"))
                self.assertEqual((s.fuel, s.wear), (12.5, (30, 29, 28, 28)))
                self.assertEqual(s.tyre_temp, (95, 95, 90, 90))
                self.assertEqual((s.gap_ahead_s, s.gap_behind_s), (1.8, 2.5))
                self.assertEqual((s.tyre, s.rain_in_min, s.ers_percent), ("medium", 7, 50))
                self.assertEqual(s.damage, {"front left wing": 20})
                self.assertEqual((s.car_ahead["position"], s.car_ahead["name"]), (4, "DRIVER4"))
                self.assertEqual(s.lap_fraction, 0.5)

    def test_bad_packets_are_refused(self):
        d = F1Decoder()
        d.feed(b"junk")
        for p in packets():
            d.feed(p[:-1])
        self.assertIsNone(d.snapshot())
        self.assertIn("Unexpected size", d.problem)

    def test_leader_has_no_car_ahead(self):
        s = snap(position=1)
        self.assertIsNone(s.gap_ahead_s)
        self.assertIsNone(s.car_ahead)


class EngineerTest(unittest.TestCase):
    def test_fuel_strategy_and_warning(self):
        r = Race()
        for lap in range(1, 5):
            r.step(lap=lap, fraction=0.0, total_laps=10, fuel=20 - 2.5 * (lap - 1), last_ms=83000)
        plan = r.eng.strategy(snap(lap=4, fraction=0.0, total_laps=10, fuel=12.5))
        self.assertAlmostEqual(plan["fuel_per_lap"], 2.5)
        self.assertAlmostEqual(plan["laps_to_go"], 7)
        self.assertAlmostEqual(plan["fuel_margin_laps"], -2)
        self.assertEqual(r.said("Fuel is short"), 1)

    def test_partial_and_pit_laps_do_not_skew_fuel(self):
        r = Race()
        r.step(lap=3, fraction=0.6, fuel=20)            # joined mid-lap
        r.step(lap=4, fraction=0.0, fuel=19)
        self.assertEqual(len(r.eng.burn), 0)
        r.step(lap=4, fraction=0.9, fuel=17, pit=1)     # pitted on this lap
        r.step(lap=5, fraction=0.0, fuel=17)
        self.assertEqual(len(r.eng.burn), 0)

    def test_tyres_called_once_and_again_after_a_stop(self):
        r = Race()
        r.step(5, lap=2, total_laps=20, wear=55).step(5, lap=2, total_laps=20, wear=75)
        self.assertEqual((r.said("getting worn"), r.said("box, box")), (1, 1))
        r.step(lap=2, total_laps=20, wear=3).step(lap=2, total_laps=20, wear=75)
        self.assertEqual(r.said("box, box"), 2)

    def test_events(self):
        r = Race().step(lap=2)
        r.step(lap=2, safety_car=1).step(lap=2).step(lap=2, wing=30, rain_in=5, penalties=5)
        for text in ("Safety car, ", "Safety car ending", "front left wing damage", "Rain expected in about 5",
                     "Penalty. 5 seconds"):
            self.assertEqual(r.said(text), 1, text)
        r.step(8, lap=2, wing=30, rain_in=5, penalties=5, position=4)
        self.assertEqual(r.said("that's P4"), 1)
        r.step(5, lap=8, finished=True, position=4)
        self.assertEqual(r.said("Chequered flag. P4"), 1)

    def test_flashback_and_new_session_reset(self):
        r = Race().step(lap=5).step(lap=4)
        self.assertEqual(r.said("Radio check"), 2)
        r.step(lap=4, uid=2)
        self.assertEqual(r.said("Radio check"), 3)

    def test_lap_time_format(self):
        self.assertEqual([lap_time(83456), lap_time(59990), lap_time(61000), lap_time(45200)],
                         ["1:23.5", "1:00.0", "1:01.0", "45.2"])
        self.assertEqual(spoken("Nice, 1:05.4. You're P4."), "Nice, 1 oh 5.4. You're P 4.")
        self.assertEqual(spoken("That was a 1:23.4."), "That was a 1 23.4.")

    def test_answers_without_ai(self):
        s = snap(wing=20)
        plan = {"laps_of_fuel": 6.5, "fuel_margin_laps": -0.5, "laps_to_go": 7}
        self.assertIn("0.5 short", local_answer("How's my fuel?", s, plan, {**Style().report(), "review": "Corner 4."}))
        self.assertIn("1.8", local_answer("gap to the car ahead", s, plan, {**Style().report(), "review": "Corner 4."}))
        self.assertIn("front left wing", local_answer("any damage?", s, plan, {**Style().report(), "review": "Corner 4."}))
        self.assertIn("Corner 4", local_answer("where am I losing time?", s, plan, {"review": "Corner 4."}))
        self.assertIn("P5", local_answer("what position am I in", s, plan, {**Style().report(), "review": "Corner 4."}))


class TyreRequestTest(unittest.TestCase):
    def test_requests(self):
        f1 = snap()
        for said, phrase in (("Change tyre to soft", "set soft tyres"), ("Put me on the hards.", "set hard tyres"),
                             ("Switch to intermediates", "set intermediates"), ("give me wets", "set full wets"),
                             ("change tires to medium", "set medium tyres")):
            self.assertIn(phrase, tyre_request(said, f1), said)
        self.assertIn("check the pit menu", tyre_request("Set soft tyres.", f1))
        self.assertIn("Assetto Corsa", tyre_request("change tyre to soft", replace(f1, game="Assetto Corsa")))
        for said in ("Should I change to softs?", "How are my soft tyres?", "change to soft or medium",
                     "Don't put softs on", "How's my fuel?"):
            self.assertIsNone(tyre_request(said, f1), said)


class StyleTest(unittest.TestCase):
    def setUp(self):
        self.lap, self.t = 0, 0.0

    def drive(self, style, laps, ms=83000, setup=None, fmt=2026, **habits):
        """Send whole laps through the real decoder."""
        d = F1Decoder()
        d.uid = 1
        for _ in range(laps):
            self.lap += 1
            for i in range(200):
                self.t += 0.4
                frac = i / 200
                for p in packets(fmt=fmt, lap=self.lap, fraction=frac, t=self.t, last_ms=ms, session=1,
                                 setup=setup, **driving(frac, **habits)):
                    d.feed(p)
                while d.samples:
                    style.feed(d.samples.popleft())
        return style.report()

    def test_same_result_in_every_format(self):
        reports = []
        for fmt in (2024, 2025, 2026):
            self.setUp()
            reports.append(self.drive(Style(), 5, fmt=fmt))
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(reports[0], reports[2])
        self.assertEqual({r["key"]: r["value"] for r in reports[0]["sheet"]}["front_wing"], 25)

    def test_waits_for_enough_laps(self):
        r = self.drive(Style(), 3)                  # first lap is joined, so only one is complete
        self.assertEqual((r["laps"], r["changes"], r["traits"]), (1, [], []))
        self.assertIn("2 more clean laps", summary(r))

    def test_problems_lead_to_the_right_changes(self):
        for habits, key, target in ((dict(understeer=4, spin=0), "front_wing", 26),
                                    (dict(understeer=-2, spin=0), "rear_anti_roll_bar", 5),
                                    (dict(understeer=0, spin=0.3), "diff_on_throttle", 55),
                                    (dict(understeer=0, spin=0, lock=0.3), "brake_pressure", 95)):
            with self.subTest(key=key):
                self.setUp()
                r = self.drive(Style(), 5, **habits)
                self.assertEqual([(c["key"], c["to"]) for c in r["changes"]], [(key, target)])
        self.setUp()
        self.assertEqual(self.drive(Style(), 5, understeer=0, spin=0)["changes"], [])

    def test_slower_change_is_undone_and_not_repeated(self):
        s = Style()
        self.drive(s, 5, understeer=4, spin=0)
        worse = {**CAR_SETUP, "front_wing": 26}
        r = self.drive(s, 5, ms=83600, setup=worse, understeer=4, spin=0)
        self.assertIn("0.60 seconds a lap slower", r["verdict"])
        self.assertEqual([(c["key"], c["from"], c["to"]) for c in r["changes"]], [("front_wing", 26, 25)])
        r = self.drive(s, 5, understeer=4, spin=0)
        self.assertIn("faster", r["verdict"])
        self.assertEqual([c["key"] for c in r["changes"]], ["front_anti_roll_bar"])

    def test_remembers_between_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "driver.json"
            self.drive(Style(path), 5)
            again = Style(path)
            self.assertEqual(len(again.laps), 3)
            self.assertEqual(again.report()["laps"], 3)
            path.write_text("broken")
            self.assertEqual(Style(path).laps, [])

    def test_strange_slip_data_gives_no_balance(self):
        s = Style()
        r = self.drive(s, 5, understeer=60, spin=0)
        self.assertEqual((r["balance"], r["changes"]), ([], []))


class ReviewTest(unittest.TestCase):
    def race(self, mistakes, recorder=None, fmt=2026, hz=30, **state):
        """Drive one lap per entry through the real decoder, then a bit of the next one."""
        d, rec, last, clock = F1Decoder(), recorder or Recorder(), 0, 0.0
        for number, wrong in enumerate(mistakes, 1):
            lap = make_lap(wrong)
            for ms in range(0, int(lap["t"][-1]), 1000 // hz):
                for p in packets(fmt=fmt, lap=number, last_ms=last, t=clock + ms / 1000, **state, **at_time(lap, ms)):
                    d.feed(p)
                rec.feed(d.samples.pop())
            last, clock = int(lap["t"][-1]), clock + lap["t"][-1] / 1000
        for p in packets(fmt=fmt, lap=len(mistakes) + 1, last_ms=last, t=clock, **state, **at_time(lap, 50)):
            d.feed(p)
        rec.feed(d.samples.pop())
        return rec

    def test_finds_the_corner_and_the_reason(self):
        for fmt in (2025, 2026):
            session = self.race([{}, {4: (15, 0, 0)}, {4: (15, 0, 0), 6: (0, 0, 20)}], fmt=fmt).session
            r = review(session)
            self.assertEqual([l["lap"] for l in r["laps"]], [1, 2, 3])
            self.assertEqual((r["best"]["lap"], len(r["sections"])), (1, 8))
            worst = max(r["sections"], key=lambda s: s["delta"])
            self.assertEqual(worst["corner"], 4)
            self.assertIn("km/h slower in the middle", worst["why"])
            self.assertAlmostEqual(sum(s["delta"] for s in r["sections"]),
                                   (r["laps"][1]["ms"] + r["laps"][2]["ms"]) / 2000 - r["best"]["ms"] / 1000, delta=0.01)
        third = {s["corner"]: s for s in review(session, "3")["sections"]}
        self.assertIn("full throttle", third[6]["why"])
        self.assertIn("mph", {s["corner"]: s for s in review(session, "2", mph=True)["sections"]}[4]["why"])

    def test_early_braking_and_gains(self):
        session = self.race([{1: (0, 40, 0)}, {5: (10, 0, 0)}]).session
        r = {s["corner"]: s for s in review(session, "1")["sections"]}
        self.assertEqual(review(session)["best"]["lap"], 2)
        self.assertGreater(r[1]["delta"], 0.1)
        self.assertIn("Braked 40 m earlier", r[1]["why"])
        self.assertLess(r[5]["delta"], -0.05)
        self.assertIn("carried 10 km/h more", r[5]["why"].lower())
        self.assertLess(review(session)["ideal_ms"], review(session)["best"]["ms"])
        self.assertIn("corner 1", brief(session))

    def test_marked_laps_do_not_count(self):
        rec = self.race([{4: (15, 0, 0)}, {4: (10, 0, 0)}])
        rec.session["laps"].append({**rec.session["laps"][0], "lap": 3, "ms": 60000, "note": "not valid"})
        self.assertNotEqual(review(rec.session)["best"]["lap"], 3)
        only = {**rec.session, "laps": [rec.session["laps"][2]]}
        self.assertEqual((review(only)["best"], review(only)["sections"]), (None, []))
        rec = self.race([{}, {1: (5, 0, 0)}], safety_car=1)
        self.assertEqual({l["note"] for l in rec.session["laps"]}, {"safety car"})

    def point(self, rec, lap, number, ms, last, game="F1", fraction=None):
        now = at_time(lap, ms)
        rec.feed(Point(game, 1, 0.0, number, fraction or now["fraction"], ms, last, "", "Monza", 5000, "race", 5, "soft",
                       now["speed"], now["throttle"], now["brake"], now["x"], now["y"]))

    def test_flashback(self):
        rec, lap = Recorder(), make_lap()
        end = int(lap["t"][-1])

        def drive(start, stop, number, last=0):
            for ms in range(start, stop, 40):
                self.point(rec, lap, number, ms, last)
        drive(0, 50000, 1), drive(30000, end, 1), drive(0, 200, 2, end)      # rewinds 20 seconds
        self.assertEqual(len(rec.session["laps"]), 1)
        self.assertLess(abs(rec.session["laps"][0]["t"][250] - lap["t"][250]), 100)
        drive(end - 5000, end, 1), drive(0, 200, 2, end)                     # rewinds over the line
        self.assertEqual(rec.session["laps"], [])

    def test_last_lap_and_late_lap_time(self):
        rec, lap, game = Recorder(), make_lap(), "Assetto Corsa"
        end = int(lap["t"][-1])
        for ms in range(0, end, 40):
            self.point(rec, lap, 1, ms, 0, game)
        for ms, last in ((0, 0), (40, 0), (80, end)):                        # the time shows up a bit later
            self.point(rec, lap, 2, ms, last, game)
        self.assertEqual([l["ms"] for l in rec.session["laps"]], [end])
        for ms in range(120, end, 40):
            self.point(rec, lap, 2, ms, end, game)
        self.point(rec, lap, 2, end, end + 7, game, fraction=0.999)          # flag: the lap number stays at 2
        self.assertEqual([l["ms"] for l in rec.session["laps"]], [end, end + 7])

    def test_two_laps_with_the_same_time(self):
        rec, lap = Recorder(), make_lap()
        end = int(lap["t"][-1])
        for number, last in ((1, 0), (2, end), (3, end)):
            for ms in range(0, end if number < 3 else 1000, 40):
                self.point(rec, lap, number, ms, last)
        self.assertEqual([l["lap"] for l in rec.session["laps"]], [1, 2])

    def test_last_lap_when_distance_starts_over(self):
        rec, lap = Recorder(), make_lap()
        end = int(lap["t"][-1])
        for ms in range(0, end, 40):
            self.point(rec, lap, 1, ms, 0)
        self.point(rec, lap, 1, 0, 0), self.point(rec, lap, 1, 40, end)      # over the line, still called lap 1
        self.assertEqual([l["ms"] for l in rec.session["laps"]], [end])

    def test_a_mistake_on_some_laps_is_named(self):
        session = self.race([{}, {6: (0, 0, 40)}, {2: (3, 0, 0)}, {6: (0, 0, 40)}, {3: (3, 0, 0)}, {2: (4, 0, 0)}]).session
        six = {s["corner"]: s for s in review(session)["sections"]}[6]
        self.assertIn("full throttle", six["why"])
        self.assertEqual(six["often"], "2 of 5 laps")
        after = {s["corner"]: s for s in review(self.race([{}, {1: (25, 0, 20)}]).session)["sections"]}[2]
        self.assertEqual(after["why"], "Still slow from the corner before")

    def test_saves_and_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            rec = self.race([{}, {}], Recorder(Path(folder) / "s"))
            again = Recorder(Path(folder) / "s")
            self.assertEqual(again.saved(), [rec.session["id"]])
            self.assertEqual(again.load(rec.session["id"]), json.loads(json.dumps(rec.session)))
            self.assertIsNone(again.load("..\\secret"))


class CoachTest(unittest.TestCase):
    def drive(self, mistakes, most=2, note=""):
        """[(lap, seconds into the lap, what the coach said)], and just the texts."""
        rec, coach, last, heard = Recorder(), Coach(), 0, []
        for number, wrong in enumerate(mistakes, 1):
            lap = make_lap(wrong)
            for ms in range(0, int(lap["t"][-1]), 50):
                now = at_time(lap, ms)
                p = Point("F1", 1, 0.0, number, now["fraction"], ms, last, note if number > 2 else "", "Monza", 5000, "race", 5,
                          "soft", now["speed"], now["throttle"], now["brake"], now["x"], now["y"])
                said = [coach.lap_done(rec.session, most)] if rec.feed(p) else []
                heard += [(number, ms / 1000, text) for text in said + [coach.feed(p)] if text]
            last = int(lap["t"][-1])
        return heard, [text for _, _, text in heard]

    def test_tip_comes_before_the_corner_and_praise_after(self):
        heard, texts = self.drive([{}, {4: (10, 30, 0)}, {}, {}])
        self.assertEqual(texts, ["Next corner, brake 20 m later.", texts[1]])
        self.assertRegex(texts[1], r"That's better. You found 0.\d seconds where I coached you.|You found 1")
        lap, when, _ = heard[0]
        fast = make_lap()
        first_brake = next(t for t, f, b in zip(fast["t"], fast["grid"], fast["brake"]) if f > 0.35 and b > 0.1) / 1000
        self.assertEqual(lap, 3)
        self.assertTrue(4.4 < first_brake - when < 7.6, first_brake - when)
        self.assertEqual(heard[1][0], 4)

    def test_first_corner_gets_its_tip_before_the_line(self):
        heard, texts = self.drive([{}, {1: (0, 0, 30)}, {1: (0, 0, 30)}, {}, {}])
        self.assertEqual(texts[0], "Next corner, get on the throttle earlier.")
        self.assertEqual(heard[0][0], 3)
        self.assertGreater(heard[0][1], 70)
        self.assertEqual([h[0] for h in heard if "better" in h[2]], [5])     # judged on the lap after the tip

    def test_quiet_when_it_should_be(self):
        messy = [{}, {1: (0, 30, 0), 4: (10, 30, 0), 6: (0, 0, 30), 8: (10, 0, 0)}, {}]
        self.assertEqual(self.drive(messy, most=0)[1], [])
        self.assertEqual(self.drive(messy, note="safety car")[1], [])
        self.assertEqual(self.drive([{}, {}, {}])[1], [])
        self.assertLessEqual(len(self.drive(messy, most=1)[1]), 1)

    def test_advice(self):
        self.assertEqual(advice((1, 500, 80, 700, 300), (1, 480, 90, 680, 300)),
                         "brake 20 m earlier and get on the throttle earlier")
        self.assertEqual(advice((1, 420, 90, 680, 300), (1, 500, 90, 680, 300)), "brake 20 m later")
        self.assertEqual(advice((1, None, 80, None, 300), (1, None, 90, 680, 300)), "carry more speed through the middle")
        self.assertEqual(advice((1, 500, 90, 680, 300), (1, 500, 90, 680, 300)), "")


class UpdateTest(unittest.TestCase):
    def reply(self, data, length=None):
        out = io.BytesIO(data)
        out.headers = {"Content-Length": str(len(data) if length is None else length)}
        return mock.patch("urllib.request.urlopen", return_value=out)

    def release(self, tag, name=updates.SETUP, digest="sha256:abc"):
        return self.reply(json.dumps({"tag_name": tag, "body": "Faster", "assets": [
            {"name": name, "digest": digest, "browser_download_url": "https://example.test/setup"}]}).encode())

    def test_newer(self):
        for a, b, expected in (("1.10", "1.9", True), ("1.0.0", "1.0", False), ("1.0", "1.0.1", False), ("2.0", "1.9.9", True)):
            self.assertEqual(updates.newer(a, b), expected, (a, b))

    def test_finds_only_newer_releases_it_can_check(self):
        with self.release("v99.0"):
            self.assertEqual(updates.find(), {"version": "99.0", "url": "https://example.test/setup", "sha256": "abc", "news": "Faster"})
        with self.release("v" + updates.VERSION):
            self.assertIsNone(updates.find())
        for wrong in ({"name": "other.exe"}, {"digest": None}, {"digest": "md5:abc"}, {"digest": ""}):
            with self.release("v99.0", **wrong), self.assertRaises((KeyError, ValueError, AttributeError)):
                updates.find()

    def test_a_wrong_or_cut_off_download_is_never_kept_or_run(self):
        good = hashlib.sha256(b"installer").hexdigest()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(updates, "DATA", Path(folder)), \
                mock.patch("subprocess.Popen") as run:
            for data, length in ((b"something else", None), (b"instal", 9)):
                with self.reply(data, length), self.assertRaises(OSError):
                    updates.install({"url": "x", "sha256": good}, lambda percent: None)
                self.assertEqual(list(Path(folder).iterdir()), [])
            run.assert_not_called()
            seen = []
            with self.reply(b"installer"):
                updates.install({"url": "x", "sha256": good}, seen.append)
            run.assert_called_once()
            self.assertEqual(seen, [100])
            updates.clean()
            self.assertEqual(list(Path(folder).iterdir()), [])


class AccountTest(unittest.TestCase):
    def test_accounts(self):
        with tempfile.TemporaryDirectory() as folder:
            a = Accounts(folder)
            one = a.create("  Max  ", "test-pass", {"game": "f1"})
            self.assertEqual(a.list(), [{"id": one, "name": "Max"}])
            self.assertEqual([a.check(one, p) for p in ("test-pass", "Test-pass", "")], [True, False, False])
            self.assertNotIn("test-pass", (a.folder(one) / "profile.json").read_text())
            for name, password in (("max", "test-pass"), ("", "test-pass"), ("Lando", "abc")):
                with self.assertRaises(ValueError):
                    a.create(name, password, {})
            a.save_settings(one, {"game": "ac"})
            self.assertEqual(a.profile(one), ("Max", {"game": "ac"}))
            self.assertTrue(a.check(one, "test-pass"))
            self.assertIsNone(a.remembered())
            a.remember(one)
            self.assertEqual(a.remembered(), one)
            a.remember(None)
            self.assertIsNone(a.remembered())
            with self.assertRaises(ValueError):
                a.check("..\\x", "test-pass")

    def test_settings(self):
        cfg = json.loads(json.dumps(CFG))
        voice = cfg["voice"]
        settings.use(cfg, CFG, {"game": "ac", "voice": {"volume": 0.4, "name": "nobody"}, "topics": {"laps": False}})
        self.assertEqual((cfg["game"], voice["volume"], voice["name"], cfg["topics"]["laps"], cfg["topics"]["fuel"]),
                         ("ac", 0.4, "bm_george", False, True))
        settings.change(cfg, "voice.speed", "9")
        self.assertEqual(cfg["voice"]["speed"], 1.5)
        settings.change(cfg, "language", "it")
        self.assertEqual(voice["name"], "im_nicola")
        for name, value in (("game", "gt7"), ("ai.model", "x"), ("topics.laps", "yes"), ("push_to_talk", "nope"),
                            ("voice.name", "bm_george")):
            with self.assertRaises((KeyError, ValueError)):
                settings.change(cfg, name, value)
        settings.change(cfg, "voice.name", "if_sara")
        saved = settings.personal(cfg)
        self.assertNotIn("ai", saved)
        settings.use(cfg, CFG, {})                                           # the next driver gets clean defaults
        self.assertEqual((cfg["game"], cfg["topics"]["laps"], voice["name"]), ("auto", True, "bm_george"))
        settings.use(cfg, CFG, saved)
        self.assertEqual((cfg["language"], voice["name"]), ("it", "if_sara"))


class LanguageTest(unittest.TestCase):
    def everything_said(self):
        """Every sentence in the code that can be spoken, with the gaps filled in."""
        texts = [PREVIEW]                            # login messages stay in English, like the menus
        for name in ("engineer.py", "brain.py", "style.py", "review.py", "main.py"):
            source = Path(__file__).with_name(name).read_text(encoding="utf-8")
            source = source.split("class Api:")[0]
            texts += re.findall(r"""(?:Call\(|self\.call\(|return |tips\.append\(|text = |else |in snap\.flag )f?"([A-Z][^"{]+[.?!])\"""", source)
        r = Race()
        for lap in range(1, 9):
            r.step(lap=lap, total_laps=9, fuel=20 - 2.5 * lap, last_ms=83000 - lap, wear=20 + 9 * lap)
        r.step(lap=8, total_laps=20, safety_car=2, wear=60).step(lap=8, total_laps=20, wing=30, rain_in=5, penalties=5)
        r.step(8, lap=8, total_laps=20, position=4).step(8, lap=8, total_laps=20, position=6)
        r.step(lap=8, total_laps=20, rain_in=0).step(lap=9, finished=True, position=4)
        texts += r.heard
        plan = {"laps_of_fuel": 6.5, "fuel_margin_laps": -0.5, "laps_to_go": 7, "laps_until_tyres_worn_out": 3,
                "wear_per_lap": 4.0}
        style = {"tips": [], "changes": [{"name": "Front wing", "from": 25, "to": 26}, {"name": "Brake pressure", "from": 97, "to": 95}],
                 "verdict": "Your last setup change made you 0.60 seconds a lap slower.", "laps": 1, "needed": 3,
                 "review": brief(ReviewTest().race([{}, {4: (15, 0, 0), 5: (0, 30, 0)}]).session)}
        for s in (snap(wing=20), snap(position=1, rain_in=3)):
            for p in (plan, {**plan, "fuel_margin_laps": 1.2}, {}):
                for q in ("fuel", "box", "tyres", "gap", "damage", "weather", "position", "last lap", "laps left", "setup",
                          "faster", "corner", "banana"):
                    texts.append(local_answer(q, s, p, style))
        texts += CoachTest().drive([{}, {1: (0, 30, 0), 4: (10, 30, 20), 6: (0, 0, 30)}, {}, {}])[1]
        texts += ["Corner after this one, brake 15 m earlier and get on the throttle earlier.",
                  "Corner 7, carry more speed through the middle."]
        texts += [tyre_request("change to soft", snap()), summary({**style, "changes": []}),
                  summary({**style, "changes": [], "laps": 3, "verdict": ""})]
        return texts

    def test_every_sentence_is_translated(self):
        texts = self.everything_said()
        self.assertGreater(len(texts), 80)
        for lang in ORDER:
            missed = io.StringIO()
            with contextlib.redirect_stdout(missed):
                said = [translate(t, lang) for t in texts]
            self.assertEqual(missed.getvalue(), "")
            self.assertNotIn("{", " ".join(said))
            left = [t for t in said if re.search(r"\b(the|you|your|front|rear|wing|laps|damage|slower|earlier)\b", t)]
            self.assertEqual(left, [])

    def test_examples(self):
        self.assertEqual(translate("Nice, 1:23.1, that's your best so far. You're P4.", "es"),
                         "Bien, 1:23.1, tu mejor vuelta hasta ahora. Vas P4.")
        self.assertEqual(translate("We have front left wing damage and DRS fault.", "it"),
                         "Abbiamo danni: ala anteriore sinistra e guasto al DRS.")
        self.assertEqual(translate("Try Front wing from 25 to 26, Brake pressure from 97 to 95.", "fr"),
                         "Essaie ceci : Aileron avant de 25 à 26, Pression des freins de 97 à 95.")
        self.assertEqual(translate("Race at Monza.", "pt"), "Corrida em Monza.")
        self.assertEqual(spoken("Tour en 1:23.4, 12 km/h plus lent, 40 m", "fr"),
                         "Tour en 1 23,4, 12 kilomètres heure plus lent, 40 mètres")

    def test_understands_questions(self):
        f1 = snap()
        for lang, fuel, soft, should in (
                ("es", "¿Cómo voy de combustible?", "Cambia a neumáticos blandos", "¿Debo cambiar a blandos?"),
                ("fr", "Combien de carburant ?", "Mets les pneus tendres", "Est-ce que je dois mettre les tendres ?"),
                ("it", "Quanto carburante ho?", "Cambia le gomme, metti le morbide", "Devo mettere le morbide?"),
                ("pt", "Quanto combustível eu tenho?", "Troca para pneus macios", "Devo trocar para macios?")):
            self.assertIn("fuel", keywords(fuel, lang).split())
            self.assertIn("set soft tyres", tyre_request(soft, f1, lang), lang)
            self.assertIsNone(tyre_request(should, f1, lang), lang)
            self.assertIn(GAME_PHRASES[lang]["soft"], translate(tyre_request(soft, f1, lang), lang))
            self.assertIn("check the pit menu", tyre_request(GAME_PHRASES[lang]["inter"], f1, lang))
            self.assertTrue(voices_for(lang))
            self.assertEqual(set(HEARD[lang]), set(HEARD["es"]))


class ButtonTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual([binding_name(b) for b in ("key:75", "key:163", "key:113", "wheel:0:4")],
                         ["K", "Right Ctrl", "F2", "Wheel button 5"])


class AssettoCorsaTest(unittest.TestCase):
    def test_reads_shared_memory(self):
        prefix = f"Local\\test_engineer_{os.getpid()}_"   # never the real game's names
        g = ACGraphics(packetId=1, status=2, session=2, completedLaps=4, position=3, iLastTime=95000,
                       numberOfLaps=12, tyreCompound="Semislicks (SM)", normalizedCarPosition=0.25,
                       iCurrentTime=31000, carCoordinates=(10, 5, -20))
        p = ACPhysics(fuel=33.5, tyreWear=(98, 97, 99, 99), tyreCoreTemperature=(80, 81, 82, 83),
                      carDamage=(20, 0, 0, 0, 0), roadTemp=28, speedKmh=212.5, gas=0.75, brake=0.25)
        st = ACStatic(numCars=16, carModel="ks_ferrari", track="spa", trackSPlineLength=7004.0)
        src = ACSource(prefix)
        self.assertIsNone(src.poll())                     # game not running
        maps = []
        for name, data in (("graphics", g), ("physics", p), ("static", st)):
            m = mmap.mmap(-1, 4096, tagname=prefix + name)
            m[:ctypes.sizeof(data)] = bytes(data)
            maps.append(m)
        s = src.poll()
        self.assertEqual((s.game, s.lap, s.total_laps, s.position, s.cars), ("Assetto Corsa", 5, 12, 3, 16))
        self.assertEqual((s.fuel, s.wear, s.track, s.tyre), (33.5, (2, 3, 1, 1), "spa", "Semislicks (SM)"))
        self.assertEqual((s.damage, s.track_temp, s.lap_fraction), ({"front": 20}, 28, 0.25))
        self.assertEqual(len(Engineer(CFG).update(s, 0)), 1)
        point = src.samples.pop()
        self.assertEqual((point.lap, point.lap_ms, point.speed, point.throttle, point.x, point.y, point.length),
                         (5, 31000, 212.5, 0.75, 10, -20, 7004.0))
        g.status = 3                                      # paused
        maps[0][:ctypes.sizeof(g)] = bytes(g)
        self.assertIsNone(src.poll())
        for m in maps:
            m.close()

    def test_struct_offsets(self):
        # Hand-computed from the published layout.
        self.assertEqual(ACGraphics.completedLaps.offset, 132)
        self.assertEqual(ACGraphics.tyreCompound.offset, 176)
        self.assertEqual(ACGraphics.normalizedCarPosition.offset, 248)
        self.assertEqual(ACPhysics.tyreWear.offset, 120)
        self.assertEqual(ACPhysics.tyreCoreTemperature.offset, 152)


if __name__ == "__main__":
    unittest.main()
