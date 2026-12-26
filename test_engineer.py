"""Run: python -m unittest"""
import ctypes
import json
import base64
import contextlib
import hashlib
import io
import mmap
import os
import re
import struct
import tempfile
import threading
import time
import unittest
import zlib
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

import main
import pads
import settings
import updates
from accounts import Accounts
from brain import Brain, local_answer, tyre_request
from coach import Coach, advice
from dutch import FILES, DutchVoice
from engineer import NORMAL, URGENT, Engineer, count, lap_time
from language import COMMANDS, GAME_PHRASES, HEARD, ORDER, QUESTIONS, command, keywords, spoken, translate
from main import PREVIEW, Api, App
from records import Records
from review import Recorder, brief, review
from sim import CAR_SETUP, at_time, driving, grid_order, make_lap, packets
from spotter import SHOUTS
from style import LOCK_TIP, SPIN_TIP, Style, summary
from telemetry import ACGraphics, ACPhysics, ACSource, ACStatic, F1Decoder, Point
from voice import DEVICES, Microphone, Speaker, binding_down, binding_name, guess_device, learn_binding, radio_tone, voices_for

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))


def snap(**kw):
    d = F1Decoder()
    for p in packets(**kw):
        d.feed(p)
    return d.snapshot()


class Race:
    """Feeds telemetry states to an engineer, one second apart, and collects what it says."""
    everything = []                                  # what all races together have said, for the translation test

    def __init__(self):
        self.eng, self.now, self.heard = Engineer(CFG), 0.0, []

    def step(self, seconds=2, **kw):
        for _ in range(seconds):
            self.now += 1
            said = [c.text for c in self.eng.update(snap(**kw), self.now)]
            self.heard += said
            self.everything += said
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

    def test_gaps_are_measured(self):
        """The game can say 0.0 for someone ten seconds away, right after places change."""
        for told in (0, 300):
            d, e, heard = F1Decoder(), Engineer(CFG), []
            for i in range(0, 300, 5):                      # 50 m/s, 40 metres to the car ahead and 500 to the one behind
                for p in packets(t=i / 10, lap=3, fraction=0.2 + i * 0.001, gap_ahead_ms=told, gap_behind_ms=told, apart=(40, 500)):
                    d.feed(p)
                s = d.snapshot()
                self.assertNotEqual(s.gap_behind_s, 0)
                e.watch_fight(s, False, i / 10)
                heard += [c.text for c in e.update(s, i / 10)] if i > 105 else []
            self.assertAlmostEqual(s.gap_ahead_s, 0.8, delta=0.02)
            self.assertAlmostEqual(s.gap_behind_s, 10, delta=0.02)
            self.assertFalse(e.fighting)
            self.assertEqual([h for h in heard if "right behind" in h], [])
        for i in range(300, 330, 5):                        # they catch up, and you have to go back a bit
            for p in packets(t=i / 10, lap=3, fraction=0.2 + i * 0.001, apart=(40, 5)):
                d.feed(p)
        self.assertAlmostEqual(d.snapshot().gap_behind_s, 0.1, delta=0.02)
        for i in range(200, 230, 5):
            for p in packets(t=i / 10, lap=3, fraction=0.2 + i * 0.001, apart=(40, 100)):
                d.feed(p)
        self.assertAlmostEqual(d.snapshot().gap_behind_s, 2.0, delta=0.05)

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


    def test_race_control(self):
        for fmt in (2024, 2025, 2026):
            with self.subTest(fmt=fmt):
                d = F1Decoder()
                def news(code, rest=b"", **kw):
                    for p in packets(fmt=fmt, event=(code, rest), **kw):
                        d.feed(p)
                    return d.snapshot().news
                who = lambda name: {"name": name, "number": 0}
                self.assertEqual(news(b"FTLP", struct.pack("<Bf", 7, 81.234)), (("fastest lap", who("DRIVER7"), False, 81234),))
                self.assertEqual(d.snapshot().news, ())                      # told once
                self.assertEqual(news(b"FTLP", struct.pack("<Bf", 3, 80.5)), (("fastest lap", who("DRIVER3"), True, 80500),))
                self.assertEqual(news(b"RTMT", bytes([1, 8])), (("out", who("DRIVER1"), False),))
                self.assertEqual(len(news(b"RTMT", bytes([1, 2]))), fmt == 2024)     # 2 means finished, 2024 gives no reason
                self.assertEqual(news(b"RDFL"), (("red flag",),))
                self.assertEqual(news(b"SCAR", bytes([1, 1])), (("safety car", "safety car", False),))
                self.assertEqual(news(b"SCAR", bytes([2, 3])), (("safety car", "virtual safety car", True),))
                for kind, what in ((1, 0), (1, 2), (3, 3), (0, 3)):                             # coming out, back in the pits, formation lap
                    self.assertEqual(news(b"SCAR", bytes([kind, what])), ())
                self.assertEqual(news(b"DRSE") + news(b"BUTN", bytes([1, 0, 0, 0])), ())
                self.assertEqual(news(b"LGOT", t=10.0, speed=0), ())
                self.assertEqual([(k, round(v, 2)) for k, v in news(b"DRSE", t=10.25, speed=2)], [("start", 0.25)])
                self.assertEqual(news(b"LGOT", t=20.0, speed=5) + news(b"DRSE", t=20.2, speed=9), ())        # rolling already
                self.assertEqual(d.problem, None)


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
        r.step(lap=2, fraction=0.5, safety_car=1).step(lap=2, fraction=0.5).step(lap=2, wing=30, rain_in=5, penalties=5)
        for text in ("Safety car, ", "Safety car ending", "front left wing damage", "Rain expected in about 5",
                     "Penalty. 5 seconds"):
            self.assertEqual(r.said(text), 1, text)
        r.step(8, lap=2, wing=30, rain_in=5, penalties=5, position=4)
        self.assertEqual(r.said("that's P4"), 1)
        r.step(5, lap=8, finished=True, position=4)
        self.assertEqual(r.said("Chequered flag. P4"), 1)

    def flags(self, *steps, **always):
        """What you hear about flags. Every step is (seconds, what the game shows), or a piece of news."""
        r, news, heard = Race().step(lap=3, fraction=0.5), (), []
        for step in steps:
            if step[0] == "news":
                news = (("safety car", *step[1:]),)
                continue
            for _ in range(step[0]):
                r.now += 1
                said = [c.text for c in r.eng.update(replace(snap(**{"lap": 3, "fraction": 0.5, **always, **step[1]}), news=news), r.now)]
                r.everything += said
                heard += [text for text in said if "flag" in text or "afety car" in text]
                news = ()
        self.holding = r.eng.holding
        return heard

    def test_green_after_yellow(self):
        yellow, green = "Yellow flag, be careful.", "Green flag."
        self.assertEqual(self.flags((3, {"flag": 3}), (5, {})), [yellow, green])
        self.assertEqual(self.flags((3, {"flag": 3}), (1, {"flag": 1})), [yellow, green])               # F1 shows it right away
        self.assertEqual(self.flags((3, {"flag": 3}), (1, {}), (3, {"flag": 3}), (4, {})), [yellow, green])     # gone for a moment
        self.assertEqual(self.flags((2, {"flag": 3}), (3, {}), (2, {"flag": 3}), (3, {})), [yellow, green] * 2)
        self.assertEqual(self.flags((3, {"flag": 1}), (3, {}), (3, {"flag": 1})), [])                   # nothing was wrong
        self.assertEqual(self.flags((3, {"flag": 3}), (3, {"pit": 1}), (3, {})), [yellow])
        self.assertEqual(self.flags((3, {"flag": 3}), (3, {}), session=5), [yellow, green])
        self.assertEqual(self.flags((3, {"flag": 3}), (3, {"flag": 3, "safety_car": 1}), (3, {"safety_car": 1}))[-1][:10], "Safety car")

    def test_green_after_a_safety_car(self):
        out, ending, green = "Safety car, safety car. Mind your delta.", "Safety car ending. Get ready to go.", "Green flag, green flag. The race is on."
        out += " This could be a cheap stop. Consider boxing."
        behind = {"safety_car": 1, "total_laps": 20, "window": (8, 11, 9)}
        coming, resumes = ("news", "safety car", False), ("news", "safety car", True)
        hear = lambda *steps: self.flags(*steps, total_laps=20, window=(8, 11, 9))
        self.assertEqual(hear((3, behind), coming, (3, behind), (3, {}), resumes, (9, {})), [out, ending, green])
        self.assertEqual(hear((3, behind), coming, (3, behind), resumes, (2, behind), (9, {})), [out, ending, green])   # the other way around
        self.assertFalse(self.holding)
        self.assertEqual(hear((3, behind), coming, (3, behind), (9, {})), [out, ending])                # not yet: passing now is a penalty
        self.assertTrue(self.holding)
        self.assertEqual(hear((3, behind), (3, {}), (3, {"lap": 4, "fraction": 0.01})), [out, ending, green])           # older games: at the line
        self.assertEqual(hear((3, behind), (3, {"lap": 4, "fraction": 0.01})), [out, green])
        self.assertEqual(hear((3, behind), (3, {}), (9, {"flag": 3}), (3, {}))[:3], [out, ending, "Yellow flag, be careful."])
        self.assertEqual(hear((3, behind), resumes, (3, {}), (3, behind), resumes, (3, {})), [out, green] * 2)
        self.assertEqual(hear((3, behind), (3, {"finished": True}))[1:], ["Chequered flag. P5. Good job."])

    def test_green_after_a_virtual_one(self):
        virtual, resumes = {"safety_car": 2}, ("news", "virtual safety car", True)
        for steps in (((3, virtual), ("news", "virtual safety car", False), (3, virtual), resumes, (3, {})),
                      ((3, virtual), ("news", "virtual safety car", False), (3, virtual), (3, {}))):
            self.assertEqual([h.split(". ")[0] for h in self.flags(*steps)],
                             ["Virtual safety car, virtual safety car", "Virtual safety car ending", "Green flag, green flag"])

    def test_race_news(self):
        r = Race()
        r.eng.name = "Max"
        r.step(lap=1)
        self.assertEqual(r.said("Radio check, Max. Race at Monza"), 1)
        def news(*what, lap=4):
            r.now += 1
            said = [c.text for c in r.eng.update(replace(snap(lap=lap), news=what), r.now)]
            r.everything += said
            return said
        who = lambda name, number=0: {"name": name, "number": number}
        fast = lambda name, mine, ms: ("fastest lap", who(name), mine, ms)
        self.assertEqual(news(fast("VERSTAPPEN", False, 81234), lap=2), [])             # everyone sets one at first
        r.step(4, lap=4)
        self.assertEqual(news(fast("VERSTAPPEN", False, 81234)), ["Verstappen has the fastest lap, 1:21.2."])
        self.assertEqual(news(fast("NORRIS", False, 81200)), [])                        # not every few seconds
        self.assertEqual(news(fast("ME", True, 81000)), ["You have the fastest lap of the race."])
        self.assertEqual(news(("out", who("DE VRIES"), False), ("out", who(""), False), ("out", who("ME"), True)), ["De Vries is out of the race."])
        self.assertEqual(news(("out", who("Player", 33), False), ("out", who("xX_S1mon_Xx", 4), False)),
                         ["Number 33 is out of the race.", "Simon is out of the race."])
        self.assertEqual(news(("red flag",)), ["Red flag. Slow down and come back to the pits."])
        r.step(5, lap=8, finished=True, position=4)
        self.assertEqual(r.said("Chequered flag. P4. Good job, Max."), 1)

    def fight(self, seconds, tight, r=None, **kw):
        """What you hear with somebody close to you, or not."""
        r = r or Race()
        app = SimpleNamespace(engineer=r.eng, cfg=CFG, quiet=False, later=getattr(r, "later", {}),
                              speaker=SimpleNamespace(say=lambda text, *_: r.heard.append(text)))
        r.heard = []
        for _ in range(seconds):
            r.now += 1
            s = snap(**{"lap": 3, **kw})
            r.eng.watch_fight(s, tight, r.now)
            for c in r.eng.update(s, r.now):
                App.call(app, c.text, c.priority, c.ttl, c.topic, c.brief)
            App.after_fight(app, time.monotonic())
        r.later = app.later
        return r

    def test_quiet_in_a_fight(self):
        calm = self.fight(3, False, lap=3, wear=20)
        busy = self.fight(3, True, lap=3, wear=20)
        self.assertEqual(calm.heard, busy.heard)                                        # the radio check is always said
        for r, tight in ((calm, False), (busy, True)):
            self.fight(4, tight, r, lap=4, last_ms=81000, wear=55, total_laps=20)
        self.assertEqual([h for h in calm.heard if "1:21.0" in h or "getting worn" in h], calm.heard)
        self.assertEqual((len(calm.heard), busy.heard), (2, []))                        # no lap time, and the tyres can wait
        self.fight(2, True, busy, lap=5, last_ms=81000, wear=55, safety_car=0, total_laps=6)
        self.assertEqual(busy.heard, ["2 laps to go."])                                 # short and useful
        self.fight(1, True, busy, lap=5, last_ms=81000, wear=80, total_laps=6)
        self.assertEqual(busy.heard, ["Tyres are finished. Box this lap, box, box."])   # can't wait
        self.fight(4, False, busy, lap=5, fraction=0.3, last_ms=81000, wear=80, total_laps=6)
        self.assertEqual(busy.heard, [])                                                # still busy for a few seconds after it
        self.fight(3, False, busy, lap=5, fraction=0.3, last_ms=81000, wear=80, total_laps=6)
        self.assertEqual(len(busy.heard), 1)
        self.assertIn("Tyres are getting worn", busy.heard[0])                          # what was held back
        for kw in ({"gap_ahead_ms": 500}, {"gap_behind_ms": 400}):
            self.assertTrue(self.fight(2, False, **kw).eng.fighting)
        for kw in ({"gap_behind_ms": 400, "finished": True}, {"gap_behind_ms": 400, "safety_car": 1}, {"gap_behind_ms": 400, "speed": 0},
                   {"gap_behind_ms": 400, "session": 5}, {"gap_behind_ms": 900}):
            self.assertFalse(self.fight(2, False, **kw).eng.fighting, kw)

    def test_overtakes_are_short_in_a_fight(self):
        names = ["ANN", "BO", "CEES", "ME", "DE VRIES"] + ["X"] * 17
        for tight, said in ((False, "You're past De Vries. Good job, that's P4."), (True, "You're past De Vries.")):
            r = self.fight(4, tight, position=5, names=names)
            self.fight(7, tight, r, position=4, names=names)
            self.assertEqual([h for h in r.heard if "past" in h or "P4" in h], [said])

    def test_reaction_comes_right_away(self):
        r = Race().step(lap=1)
        said = [c.text for c in r.eng.update(replace(snap(lap=1), news=(("start", 0.234),)), r.now)]
        r.everything += said
        self.assertEqual(said, ["Your reaction at the start was 0.23 seconds."])
        r.step(4, lap=2, last_ms=90000)
        self.assertEqual(r.said("reaction"), 0)                                         # not again after the lap

    def test_laps_left_come_at_the_line(self):
        r, first = Race(), []
        for lap in range(1, 6):
            r.step(4, lap=lap, fraction=0.5, total_laps=5, last_ms=83000)
            if lap < 5:                                 # the new lap number can come just before the car is over the line
                calls = r.eng.update(snap(lap=lap + 1, fraction=0.999, total_laps=5, last_ms=83000), r.now)
                first.append([(c.text, c.priority) for c in calls])
        self.assertEqual(first, [[], [("3 laps to go.", NORMAL)], [("2 laps to go.", NORMAL)], [("Last lap. Bring it home.", URGENT)]])
        self.assertEqual((r.said("Last lap"), r.said("laps to go"), r.said("That was a 1:23.0")), (0, 0, 4))
        r.step(4, lap=5, fraction=0.99, total_laps=5, finished=True)
        self.assertEqual(r.said("Last lap"), 0)

    def test_personal_best_in_a_race(self):
        r = Race()
        for lap, last, record in ((1, 0, 83000), (2, 84000, 83000), (3, 82600, 82600), (4, 82700, 82600)):
            for _ in range(3):                          # the records already know the new time when the report comes
                r.now += 1
                r.heard += [c.text for c in r.eng.update(replace(snap(lap=lap, last_ms=last), record_ms=record), r.now)]
        r.everything += r.heard
        self.assertEqual((r.said("New personal best, 1:22.6, 0.4 faster than before"), r.said("personal best")), (1, 1))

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


class QualifyingTest(unittest.TestCase):
    """Q1 with 20 cars, so 15 go through."""
    BESTS = {1: 80000, 2: 80200, 3: 80300, 16: 81500, 17: 81600}

    def lap(self, r, number, last_ms, position=17, bests=None, **kw):
        """Over the line into this lap, and round to just before the line again."""
        state = dict(session=5, lap=number, last_ms=last_ms, position=position, bests=bests, **kw)
        for fraction in (0.0, 0.3, 0.6, 0.95):
            r.step(fraction=fraction, **state)
        return r

    def out_lap(self, **kw):
        r = Race()
        r.step(session=5, lap=1, fraction=0.02, pit=1, position=20, **kw).step(session=5, lap=1, fraction=0.1, status=3, position=20, **kw)
        for fraction in (0.5, 0.95):
            r.step(session=5, lap=1, fraction=fraction, status=3, position=20, **kw)
        return r

    def test_decodes_every_format(self):
        for fmt in (2024, 2025, 2026):
            s = snap(fmt=fmt, session=5, position=3, bests=self.BESTS, status=3, invalid=True, time_left=400)
            self.assertEqual((s.session, s.best_ms, s.next_ms, s.fastest_ms, s.last_safe), ("qualifying", 80300, 80200, 80000, 15))
            self.assertEqual((s.lap_type, s.lap_invalid, s.time_left_s, s.gap_ahead_s, s.car_behind), ("out lap", True, 400, None, None))
            self.assertEqual(snap(fmt=fmt, session=6).last_safe, 10)
            self.assertEqual((snap(fmt=fmt, session=8).last_safe, snap(fmt=fmt, bests=self.BESTS).fastest_ms), (0, 0))

    def test_a_whole_session(self):
        r = self.out_lap(time_left=700)
        self.assertEqual((r.said("Out lap. Warm up"), r.said("Flying lap coming up. Push.")), (1, 1))
        self.lap(r, 2, 99000, position=20, time_left=590)
        self.assertEqual((r.said("1:39"), r.said("10 minutes left")), (0, 1))                # nobody wants an out lap time
        self.lap(r, 3, 81600, bests=self.BESTS, time_left=290)
        self.assertIn("That was a 1:21.6. You're P17. 0.1 off P16, 1.6 off P1. You're in the drop zone. P15 is the last safe place.", r.heard)
        self.lap(r, 4, 82100, bests=self.BESTS, time_left=200)
        self.assertIn("1:22.1, 0.5 off your best.", r.heard)
        self.lap(r, 5, 95000, bests=self.BESTS, time_left=115)                               # cooling down
        self.assertEqual((r.said("1:35"), r.said("5 minutes left"), r.said("2 minutes left")), (0, 1, 1))
        better = {1: 80000, 2: 80200, 3: 80300}
        self.lap(r, 6, 80300, position=3, bests=better, time_left=30)
        self.assertIn("Nice, 1:20.3, that's your best so far. You're P3. 0.1 off P2, 0.3 off P1.", r.heard)
        self.assertEqual(r.said("The clock runs out on this lap"), 1)
        r.step(3, session=5, lap=7, last_ms=79900, position=1, bests={1: 79900, 2: 80000}, time_left=0, finished=True)
        self.assertEqual((r.said("Chequered flag. P1."), r.said("Nice, 1:19.9, that's your best so far. You're P1.")), (1, 1))
        self.assertEqual((r.said("drop zone"), r.said("laps to go"), r.said("Radio check")), (1, 0, 1))

    def test_a_lap_that_does_not_count(self):
        r = self.out_lap()
        self.lap(r, 2, 0)
        r.step(session=5, lap=3, last_ms=81600, position=17)
        r.step(3, session=5, lap=3, fraction=0.5, last_ms=81600, position=17, invalid=True)
        r.step(session=5, lap=4, last_ms=80000, position=17)
        self.assertEqual((r.said("This lap won't count"), r.said("1:20.0, but that lap doesn't count")), (1, 1))
        self.assertEqual(r.eng.best, 81600)

    def test_others_go_faster(self):
        r = self.out_lap()
        self.lap(r, 2, 0)
        self.lap(r, 3, 81600, position=14)
        for position in (15, 16, 17):                                                        # three cars in a row: one call
            r.step(3, session=5, lap=3, fraction=0.96, last_ms=81600, position=position)
        r.step(9, session=5, lap=3, fraction=0.96, last_ms=81600, position=17)
        self.assertEqual([h for h in r.heard if "dropped" in h],
                         ["We've dropped to P17. You're in the drop zone. P15 is the last safe place."])

    def test_answers(self):
        plan, ask = {"best_lap_ms": 80300}, lambda q, s, p: local_answer(q, s, p, {})
        s = snap(session=5, position=3, bests=self.BESTS, time_left=250)
        for question, answer in (("gap to pole?", "0.1 off P2, 0.3 off P1."), ("how long is left", "4 minutes left."),
                                 ("what's my best lap", "Best lap is 1:20.3."), ("should I box", "no stop to plan"),
                                 ("what position am I", "P3 of 20.")):
            self.assertIn(answer, ask(question, s, plan), question)
        self.assertIn("drop zone", ask("position", snap(session=5, position=18), plan))
        self.assertEqual(ask("gap", snap(session=5, position=1, bests={1: 80300}), plan), "You're the fastest so far.")
        self.assertIn("compare", ask("gap", snap(session=5, position=20), {}))
        self.assertEqual(ask("how much time is left", snap(session=5, time_left=50), plan), "50 seconds left.")

    def test_demo_order(self):
        self.assertEqual(grid_order(0, 80000)[0], 20)
        place, bests = grid_order(80130, 80000)
        self.assertEqual((place, bests[place], bests[1], len(bests)), (4, 80130, 80000, 20))
        self.assertEqual(sorted(bests.values()), list(bests.values()))


class TimeTrialTest(unittest.TestCase):
    TRIAL = dict(session=18, position=1, time_left=0)

    def lap(self, r, number, last_ms, trial, stop=0.97, **kw):
        for fraction in [f for f in (0.0, 0.08, 0.16, 0.24, 0.32, 0.4, 0.48, 0.56, 0.64, 0.72, 0.8, 0.88, 0.97) if f <= stop]:
            r.step(1, lap=number, fraction=fraction, last_ms=last_ms, trial=trial, **self.TRIAL, **kw)
        return r

    def test_decodes_every_format(self):
        for fmt in (2024, 2025, 2026):
            s = snap(fmt=fmt, trial=(81000, 80500, 80200), **self.TRIAL)
            self.assertEqual((s.session, s.best_ms, s.record_ms, s.rival_ms), ("time trial", 81000, 80500, 80200))
            self.assertEqual(snap(fmt=fmt, trial=(0, 80500, 0), **self.TRIAL).best_ms, 0)
            self.assertEqual(s.session_id, snap(fmt=fmt, uid=2, **self.TRIAL).session_id)

    def test_personal_best_rival_and_restarts(self):
        r = Race().step(1, lap=1, fraction=0.97, trial=(0, 81000, 80800), **self.TRIAL)         # the run-up
        self.lap(r, 1, 0, (0, 81000, 80800))
        self.lap(r, 2, 81500, (81500, 81000, 80800), stop=0.5)
        self.assertIn("That was a 1:21.5. 0.5 off your personal best.", r.heard)
        self.lap(r, 1, 0, (81500, 81000, 80800), uid=9)                                          # started over halfway
        self.lap(r, 2, 80700, (80700, 80700, 80800), uid=9)                                      # the game already counts it
        self.assertIn("New personal best, 1:20.7, 0.3 faster than before. That beats your rival.", r.heard)
        self.lap(r, 3, 80900, (80700, 80700, 80800), uid=9, stop=0.4)
        self.assertIn("1:20.9, 0.2 off your best.", r.heard)
        self.lap(r, 4, 80900, (80700, 80700, 80800), uid=9)                                      # gave up, the count went up
        self.assertEqual((r.said("1:20.9"), r.said("Radio check"), r.said("You're P"), r.said("fuel"), r.said("minutes")), (1, 1, 0, 0, 0))

    def test_answers(self):
        s, plan = snap(trial=(80700, 80500, 80200), **self.TRIAL), {"best_lap_ms": 80700}
        self.assertEqual(local_answer("how far behind my rival", s, plan, {}), "0.5 behind your rival.")
        self.assertEqual(local_answer("gap", replace(s, rival_ms=80800), plan, {}), "0.1 ahead of your rival.")
        self.assertEqual(local_answer("gap", replace(s, rival_ms=0), plan, {}), "0.2 off your personal best.")
        self.assertIn("doesn't matter", local_answer("fuel", s, plan, {}))

    def drive(self, runs):
        """[(lap number, mistakes, how much of the lap, session id)] with a run-up before every lap, through the real decoder."""
        d, rec, coach, style, last, heard = F1Decoder(), Recorder(), Coach(), Style(), 0, []
        for number, wrong, part, uid in runs:
            lap = make_lap(wrong)
            whole = lap["t"][-1]
            for ms in [-900, -600, -300, *range(0, int(whole * part), 40)]:
                now = {**at_time(lap, max(ms, 0)), **({"fraction": ms / 100000, "now_ms": 0} if ms < 0 else {})}
                for p in packets(session=18, uid=uid, lap=number, last_ms=last, **now):
                    d.feed(p)
                while d.samples:
                    p = d.samples.popleft()
                    if rec.feed(p):
                        coach.lap_done(rec.session, 0)
                    coach.feed(p)
                    heard.append(coach.split(p))
                    style.feed(p)
            last = int(whole) if part == 1 else last
        return rec, style, [h for h in heard if h]

    def test_starting_over_keeps_the_laps(self):
        # Whatever the game does to the lap number and session id when you start over, nothing is lost or made up.
        slow = {4: (15, 0, 0)}
        for restart in ((1, 1), (3, 1), (1, 7)):
            with self.subTest(lap=restart[0], uid=restart[1]):
                again, uid = restart
                rec, style, heard = self.drive([(1, {}, 1, 1), (2, slow, 0.5, 1), (again, slow, 1, uid), (again + 1, {}, 0.1, uid)])
                whole = [int(make_lap(m)["t"][-1]) for m in ({}, slow)]
                self.assertEqual([l["ms"] for l in rec.session["laps"]], whole)
                self.assertEqual([l["note"] for l in rec.session["laps"]], ["", ""])
                self.assertEqual(len({l["lap"] for l in rec.session["laps"]}), 2)
                self.assertEqual(len(style.laps), 2)

    def reset(self, stop, again, uid, runs, tips=0):
        """Two whole laps, a third one until you press reset, a run-up from halfway round and then a whole lap. Returns what was said when."""
        d, rec, coach, style, last, heard = F1Decoder(), Recorder(), Coach(), Style(), 0, []
        slow, t = {4: (10, 20, 0), 7: (12, 20, 0)}, 0.0
        for part, number, wrong, start, end, session in (("one", 1, {}, 0, 1, 1), ("two", 2, slow, 0, 1, 1), ("dropped", 3, slow, 0, stop, 1),
                                                         ("run-up", again, slow, 0.6, 1, uid), ("timed", again + 1, slow, 0, 1, uid),
                                                         ("next", again + 2, {}, 0, 0.05, uid)):
            lap = make_lap(wrong)
            begin, finish = (float(np.interp(x, lap["grid"], lap["t"])) for x in (start, end))
            t = 0.0 if part == "run-up" and uid != 1 else t
            for ms in np.arange(begin, finish, 80):
                t += 0.08
                now = at_time(lap, ms)
                if part == "run-up":
                    now["now_ms"] = ms - begin if runs else 0
                for p in packets(session=18, uid=session, lap=number, last_ms=last, t=t, **now):
                    d.feed(p)
                while d.samples:
                    p = d.samples.popleft()
                    if rec.feed(p):
                        coach.lap_done(rec.session, tips)
                    heard += [(part, text) for text in (coach.feed(p), coach.split(p)) if text]
                    if part == "run-up":
                        self.assertIsNone(coach.delta)
                    style.feed(p)
            last = int(finish) if part in ("one", "two", "timed") else last
        self.assertEqual([l["ms"] for l in rec.session["laps"]], [int(make_lap(m)["t"][-1]) for m in ({}, slow, slow)])
        self.assertEqual(len(style.laps), 3)
        return heard

    def test_reset_puts_you_halfway_round(self):
        # "First sector, 71.4 faster" after a reset: the car was put down a bit before the line, with a new lap time.
        for stop, calls in ((0.1, 0), (0.5, 1), (0.63, 1), (0.9, 2)):
            for again, uid, runs in ((1, 9, False), (3, 1, False), (3, 1, True), (1, 1, True)):
                with self.subTest(stop=stop, lap=again, uid=uid, clock_runs=runs):
                    heard = self.reset(stop, again, uid, runs)
                    self.assertEqual([part for part, _ in heard], ["two"] * 2 + ["dropped"] * calls + ["timed"] * 2)
                    for _, text in heard:
                        self.assertRegex(text, r"same as your best\.$|, 0\.\d slower\.$")

    def test_tips_wait_for_the_lap_after_a_reset(self):
        for stop in (0.1, 0.5, 0.9):
            tips = [(part, text) for part, text in self.reset(stop, 1, 9, False, tips=2) if "sector" not in text and "better" not in text]
            self.assertEqual([part for part, _ in tips if part != "dropped"], ["timed"] * 2, tips)

    def test_reset_close_to_where_you_are(self):
        r = Race()
        self.lap(r, 1, 0, (0, 81000, 0))
        self.lap(r, 2, 81500, (81500, 81000, 0), stop=0.72)
        r.step(1, lap=2, fraction=0.66, last_ms=81500, trial=(81500, 81000, 0), t=0.0, **self.TRIAL)
        r.step(1, lap=2, fraction=0.97, last_ms=81500, trial=(81500, 81000, 0), t=1.0, **self.TRIAL)
        before = len(r.heard)
        for i, fraction in enumerate((0.01, 0.08, 0.16, 0.24)):
            r.step(1, lap=3, fraction=fraction, last_ms=81500, trial=(81500, 81000, 0), t=2.0 + i, **self.TRIAL)
        self.assertEqual(r.heard[before:], [])                      # no lap time, because you didn't do a lap

    def test_sector_calls(self):
        slow = {1: (0, 0, 60), 2: (15, 0, 0)}
        _, _, heard = self.drive([(1, {}, 1, 1), (2, slow, 1, 1), (3, {}, 1, 1)])
        best, other = make_lap(), make_lap(slow)
        lost = [(other["t"][i] - best["t"][i]) / 1000 for i in (167, 334)]           # a third and two thirds of the lap
        self.assertEqual(heard[2:], ["First sector, same as your best.", "Second sector, same as your best."])
        for text, name, seconds in zip(heard, ("First", "Second"), lost):
            self.assertRegex(text, rf"^{name} sector, \d\.\d slower\.$")
            self.assertAlmostEqual(float(text.split()[2]), seconds, delta=0.15)


class DeviceTest(unittest.TestCase):
    def test_tips_fit_the_device(self):
        test = StyleTest()
        test.setUp()
        style = Style()
        test.drive(style, 6, spin=0.4, lock=0.4)
        for device in DEVICES:
            r = style.report(device)
            self.assertEqual(r["drives_with"], device)
            self.assertIn(LOCK_TIP[device], r["tips"][0])
            self.assertIn(SPIN_TIP[device], r["tips"][1])
            self.assertEqual(len(r["traits"]), 1 if device == "keyboard" else 3)

    def test_button_names(self):
        for maker, binding, device, name in ((0x045E, "wheel:0:0", "controller", "A button"), (0x045E, "wheel:0:8", "wheel", "Left stick"),
                                             (0x054C, "wheel:1:1", "controller", "Cross"), (0x046D, "wheel:0:4", "wheel", "Wheel button 5"),
                                             (0, "wheel:0:4", "controller", "Controller button 5"), (0x045E, "wheel:0:34", "controller", "D-pad down"),
                                             (0, f"pad:{0x046DC266}:4", "wheel", "Wheel button 5"), (0, f"pad:{0x046DC266}:32", "wheel", "D-pad up"),
                                             (0, f"pad:{0x046DC266}:36", "wheel", "Wheel button 33"), (0, f"pad:{0x054C0CE6}:1", "controller", "Cross")):
            with mock.patch("voice._joy_maker", return_value=maker):
                self.assertEqual(binding_name(binding, device), name)

    def test_guess(self):
        for makers, expected in (({}, "keyboard"), ({0: 0x045E}, "controller"), ({0: 0x045E, 2: 0x046D}, "wheel")):
            with mock.patch("voice._winmm") as winmm, mock.patch("voice._joy_maker", side_effect=makers.get):
                winmm.joyGetPosEx.side_effect = lambda d, info: 0 if d in makers else 165
                self.assertEqual(guess_device(), expected)

    def test_learning_a_button(self):
        presses = iter([0, 0, 1 << 35])
        with mock.patch("voice._joy_buttons", side_effect=lambda d: next(presses, 0) if d == 0 else 0), mock.patch("voice._joy_number", return_value=0), \
                mock.patch("voice._pads", **{"numbers.return_value": set()}), mock.patch("voice._key_down", return_value=False), mock.patch("time.sleep"):
            self.assertEqual(learn_binding("controller", 1), "wheel:0:35")
        with mock.patch("voice._joy_buttons", return_value=1) as joystick, mock.patch("voice._pads") as direct, mock.patch("time.sleep"), \
                mock.patch("voice._key_down", side_effect=lambda code: code == 75):
            self.assertEqual(learn_binding("keyboard", 1), "key:75")
            joystick.assert_not_called()
            direct.numbers.assert_not_called()

    # What Windows says about the buttons of a Logitech G923. The old way of asking only gets zeros from it.
    WHEEL = zlib.decompress(base64.b85decode(
              'c-qa9%?iRW5QI0OrD<tF!HZgdPM%fpAl}4-;6;1}FTRCuUT4!ysao3RBF>OaS`xnQH0Q_ty1blj0VygKlc5Y%Q9?ruvSSb^yMy;B)Faj!gV%<-wTJ6+v'
              '`FRyUW}?QAkfCdgBhW4@*W&M)3k2hi@s1pR4w1qx1TlaG=ZIp;(c};gUZQj$+ItK13OLOit{noIYv0K2WJO6<+Y^SIFWFS2WJaA&EPf;KQJMY|C4%fRC'
              'U9M=5QB>Q%j|v%;Uakn{ufIt>_=5Y;JtBpSGW&M{e4l_*PSHK`mqT!~R~BdK#w'))

    def report(self, *buttons, hat=8):
        """What the wheel sends with these buttons down, made by Windows itself."""
        layout = ctypes.create_string_buffer(self.WHEEL, len(self.WHEEL))
        size = pads.Reports(layout).size
        out, used, many = ctypes.create_string_buffer(size), (wintypes.USHORT * len(buttons))(*buttons), wintypes.ULONG(len(buttons))
        pads._hid.HidP_SetUsageValue(0, 1, 0, 0x39, hat, layout, out, size)
        if buttons:
            self.assertEqual(pads._hid.HidP_SetUsages(0, 9, 0, used, ctypes.byref(many), layout, out, size), 0x110000)
        return out.raw

    def test_every_button_of_a_wheel(self):
        reports = pads.Reports(ctypes.create_string_buffer(self.WHEEL, len(self.WHEEL)))
        for button in range(1, 26):
            self.assertEqual(reports.buttons(self.report(button)), 1 << button - 1)
        self.assertEqual(reports.buttons(self.report(1, 5, 25)), 1 | 1 << 4 | 1 << 24)
        self.assertEqual([reports.buttons(self.report(hat=h)) >> 32 for h in range(9)], [1, 1, 2, 2, 4, 4, 8, 8, 0])

    def test_talk_button_on_a_wheel(self):
        """The whole way: a wheel that sends its buttons, one that gets unplugged and comes back."""
        k = ctypes.WinDLL("kernel32")
        k.CreateNamedPipeW.restype = wintypes.HANDLE
        path, number, got = rf"\\.\pipe\race-engineer-test-{os.getpid()}", 0x046DC266, wintypes.DWORD()

        def plug_in():
            handle = wintypes.HANDLE(k.CreateNamedPipeW(path, 2, 0, 1, 4096, 4096, 0, None))
            self.addCleanup(k.CloseHandle, handle)
            return handle

        def send(wheel, *buttons):
            data = self.report(*buttons)
            self.assertTrue(k.WriteFile(wheel, data, len(data), ctypes.byref(got), None))

        def until(check):
            end = time.monotonic() + 3
            while not check() and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(check())

        wheel = plug_in()
        layout = ctypes.create_string_buffer(self.WHEEL, len(self.WHEEL))
        with mock.patch("pads.connected", return_value={path: (number, layout)}), mock.patch("voice._pads", pads.Pads()) as direct, \
                mock.patch("voice._joy_number", side_effect=lambda d: number if d == 0 else 0), mock.patch("voice._joy_buttons", return_value=0), \
                mock.patch("voice._key_down", return_value=False):
            self.assertIsNone(direct.buttons(number))                    # nothing sent yet
            until(lambda: k.ConnectNamedPipe(wheel, None) or k.GetLastError() in (0, 535))
            send(wheel, 5)                                               # held before you choose, so that isn't the one
            until(lambda: direct.buttons(number) == 1 << 4)
            real, naps = time.sleep, []

            def nap(seconds):                                            # you press it a moment after the app starts to listen
                naps.append(seconds)
                if len(naps) == 5:
                    send(wheel, 5, 24)
                real(0.02)

            with mock.patch("time.sleep", side_effect=nap):
                talk = learn_binding("wheel", 3)
            self.assertEqual(talk, f"pad:{number}:23")
            until(lambda: binding_down(talk))
            send(wheel)
            until(lambda: not binding_down(talk))
            k.CloseHandle(wheel)                                         # unplugged
            until(lambda: not direct.down)
            self.assertFalse(binding_down(talk))
            wheel = plug_in()
            direct.next_look = 0
            direct.look()
            until(lambda: k.ConnectNamedPipe(wheel, None) or k.GetLastError() in (0, 535))      # it's being read again
            send(wheel, 24)
            until(lambda: binding_down(talk))
            cfg = json.loads(json.dumps(CFG))
            settings.change(cfg, "push_to_talk", talk)                   # and it can be saved
            self.assertEqual(cfg["push_to_talk"], talk)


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
                       now["speed"], now["throttle"], now["brake"], now["x"], now["y"], 0))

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
                          "soft", now["speed"], now["throttle"], now["brake"], now["x"], now["y"], 0)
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

    def test_says_why_it_cannot_look(self):
        with mock.patch.object(updates, "find", side_effect=OSError("offline")):
            self.assertIn("internet", Api(None).find_update()["error"])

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
        settings.change(cfg, "drive_with", "keyboard")
        self.assertEqual(settings.personal(cfg)["drive_with"], "keyboard")
        settings.change(cfg, "language", "it")
        self.assertEqual(voice["name"], "im_nicola")
        for name, value in (("game", "gta"), ("ai.model", "x"), ("topics.laps", "yes"), ("drive_with", "boat"), ("push_to_talk", "nope"),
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


    def test_overlay_settings(self):
        cfg = json.loads(json.dumps(CFG))
        settings.use(cfg, CFG, {"overlay": True, "overlay_at": [-300, 20.0]})
        self.assertEqual((cfg["overlay"], cfg["overlay_at"]), (True, [-300, 20]))
        settings.use(cfg, CFG, {"overlay_at": ["left"]})
        self.assertEqual((cfg["overlay"], cfg["overlay_at"]), (False, None))


class RecordsTest(unittest.TestCase):
    def session(self, started, track="Monza", game="F1"):
        return {"game": game, "track": track, "kind": "race", "started": started, "length": 5000.0}

    def test_keeps_the_best(self):
        lap = lambda ms, note="": {"ms": ms, "note": note, "tyre": "soft"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "driver" / "records.json"
            r = Records(path)
            self.assertEqual((r.best("F1", "Monza"), r.table()), (0, []))
            one, two = "2026-01-01T10:00:00", "2026-01-02T10:00:00"
            for started, ms, note in ((one, 84000, ""), (one, 83000, ""), (one, 80000, "not valid"), (two, 83500, "")):
                r.add(self.session(started), lap(ms, note))
            r.add(self.session("2026-01-03T10:00:00", "spa", "Assetto Corsa"), lap(150000), "ks_ferrari")
            r.add(self.session("2026-01-04T10:00:00", "Suzuka"), lap(70000, "not valid"))
            r = Records(path)                           # as after a restart
            self.assertEqual((r.best("F1", "Monza"), r.best("F1", "Suzuka"), r.best("Assetto Corsa", "spa", "ks_ferrari"),
                              r.best("Assetto Corsa", "spa", "abarth500")), (83000, 0, 150000, 0))
            self.assertEqual([t["track"] for t in r.table()], ["spa", "Monza"])
            monza = r.table()[1]
            self.assertEqual((monza["laps"], monza["metres"], monza["when"], monza["tyre"]), (4, 20000, one, "soft"))
            self.assertEqual(monza["sessions"], [[one, 83000], [two, 83500]])
            path.write_text("{", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(Records(path).table(), [])

    def test_takes_laps_from_the_review(self):
        r, rec = Records(), ReviewTest().race([{}, {4: (15, 0, 0)}])
        for lap in rec.session["laps"]:
            r.add(rec.session, lap)
        self.assertEqual(r.best("F1", "Monza"), min(l["ms"] for l in rec.session["laps"] if not l["note"]))
        self.assertEqual(r.table()[0]["laps"], len(rec.session["laps"]))


class RadioTest(unittest.TestCase):
    def test_tone(self):
        wave = lambda pitch: 0.4 * np.sin(np.arange(24000) / 24000 * 2 * np.pi * pitch)
        out = radio_tone(wave(1000).astype("float32"))
        self.assertEqual((len(out), out.dtype), (24000, np.dtype("float32")))
        self.assertAlmostEqual(float(np.abs(out).max()), 0.4, 2)              # as loud as before
        spectrum = np.abs(np.fft.rfft(radio_tone((wave(1000) + wave(60)).astype("float32"))))
        self.assertLess(spectrum[60], spectrum[1000] / 100)
        self.assertEqual(float(np.abs(radio_tone(np.zeros(100, "float32"))).max()), 0)

    def test_orders(self):
        for lang, said in {"en": ("Say that again.", "Be quiet, please", "Talk to me"), "es": ("¿Qué has dicho?", "Cállate", "Háblame"),
                           "fr": ("Répète s'il te plaît", "Tais-toi !", "Parle-moi"), "it": ("Puoi ripetere?", "Silenzio", "Parlami"),
                           "pt": ("O que você disse?", "Fica quieto", "Pode falar"), "nl": ("Zeg dat nog eens", "Wees stil, alsjeblieft", "Praat maar weer")}.items():
            self.assertEqual([command(s, lang) for s in said], ["repeat", "quiet", "talk"], lang)
            self.assertEqual(set(COMMANDS[lang]), set(COMMANDS["en"]))
        self.assertEqual([command(s, "nl") for s in ("Brat weer!", "Plat weer.", "Het weer.")], ["talk", "talk", None])    # how it's heard
        self.assertIsNone(command("Shut up.", "en"))                                    # sounds too much like setup
        self.assertEqual([command(s, "en") for s in ("No.", "Thank you.", "Okay")], ["chat"] * 3)
        for question in ("How's my fuel?", "Can I talk about the setup again", "Is it quiet behind me?", ""):
            self.assertIsNone(command(question, "en"))

    def test_every_known_question_has_an_answer(self):
        style = {"tips": [], "changes": [], "review": "", "verdict": "", "laps": 1, "needed": 3}
        for lang, questions in QUESTIONS.items():
            brain = Brain({**CFG, "language": lang, "claude": False})
            for q in questions:
                self.assertTrue(brain.knows(q, snap(), {}, style), (lang, q))
            for q in ("Better of date.", "Shut up.", "No.", "Hires."):
                self.assertFalse(brain.knows(q, snap(), {}, style), (lang, q))
            self.assertEqual({command(q, lang) for q in questions}, {None, "repeat", "quiet", "talk"}, lang)
        self.assertEqual(set(QUESTIONS), {"en", *ORDER})
        r = Race()
        r.eng.update(replace(snap(), news=(("start", 0.234),)), 1)
        r.eng.update(replace(snap(), news=(("start", 0.234),)), 2)
        self.assertEqual(local_answer("How was my start?", snap(), r.eng.strategy(snap()), style), "Your reaction at the start was 0.23 seconds.")
        self.assertEqual(local_answer("How was my start?", snap(), {}, style), "I didn't see your start.")
        self.assertEqual(local_answer("Radio check.", snap(), {}, style), "Loud and clear.")

    def test_misheard_questions_are_guessed(self):
        app = App.__new__(App)
        app.brain, app.snap, app.plan, app.brief, app.report = Brain({**CFG, "claude": False}), snap(), {}, "", {"tips": [], "changes": [], "verdict": "", "laps": 1, "needed": 3}
        ears = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            for heard, guess, said in (("Better update.", "Weather update.", "Weather update."), ("Shut up.", "Set up.", "Set up."), ("Nice car.", "", "Nice car."),
                                       ("How's my fuel?", "Box.", "How's my fuel?"), ("", "Box.", "")):
                ears.transcribe.return_value, ears.guess.return_value = heard, guess
                self.assertEqual(app.understand(ears, None), said)

    def test_the_microphone_remembers_the_start(self):
        made = []

        class Stream:
            def __init__(self, callback, **_):
                self.callback, self.active = callback, False
                made.append(self)

            def start(self):
                self.active = True

            def close(self):
                self.active = False

            def hear(self, value, seconds=0.1):
                self.callback(np.full((int(16000 * seconds), 1), value, "float32"), 0, None, None)
        with mock.patch("sounddevice.InputStream", Stream), mock.patch("voice._device", return_value=None):
            m = Microphone()
            m.ready("", False)
            self.assertEqual(made, [])                                                  # not open when you aren't driving
            m.ready("", True)
            for i in range(50):
                made[0].hear(i)
            self.assertLessEqual(sum(map(len, m.heard)), 16000 * 0.51)                  # nothing older is kept
            left = iter([True, True, False])

            def pressed():
                made[-1].hear(99)
                return next(left)
            audio = m.record(pressed)
            self.assertEqual((audio[0], audio[-1], len(made)), (45, 99, 1))
            m.ready("", True)
            made[0].active = False                                                      # unplugged
            m.next_try = 0
            m.ready("", True)
            self.assertEqual(len(made), 2)
            m.ready("", False)
            self.assertEqual((m.stream, made[1].active), (None, False))
            left = iter([True, False])
            self.assertEqual(set(m.record(pressed)), {99})                              # opens by itself when it has to

    def test_quiet_keeps_the_important_calls(self):
        app = main.App.__new__(main.App)
        app.cfg, app.speaker, app.quiet, app.engineer, app.later = CFG, mock.Mock(), False, SimpleNamespace(fighting=False), {}
        said = lambda: [c.args[0] for c in app.speaker.say.call_args_list]
        self.assertIn("important", app.obey("quiet"))
        app.call("P4.", NORMAL, 5)
        app.call("Red flag.", URGENT, 5)
        self.assertEqual(said(), ["Red flag."])
        app.obey("talk")
        app.call("P4.", NORMAL, 5)
        self.assertEqual(said()[-1], "P4.")

    def test_only_saves_pictures(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()),                 mock.patch.object(main, "pictures", return_value=Path(folder) / "new"):
            saved = lambda: [p.name for p in (Path(folder) / "new").iterdir()]
            self.assertEqual(Api(None).save_picture("Monza, race: 1/2", "data:image/png;base64,iVBORw0KGgo="), "")
            self.assertEqual(saved(), ["Monza, race. 1.2.png"])
            for bad in ("", "data:text/html;base64,PGI+", "data:image/png;base64,PGI+", "data:image/png;base64,%%"):
                self.assertIn("couldn't", Api(None).save_picture("x", bad))
            self.assertEqual(len(saved()), 1)


class PitTest(unittest.TestCase):
    """F1's own strategy, said out loud."""
    def test_the_whole_window(self):
        r, at_line = Race(), {}
        plan = dict(total_laps=20, window=(8, 11, 9), position=4)
        r.step(lap=1, **plan)
        for lap in range(2, 13):
            before = len(r.heard)
            r.step(1, lap=lap, fraction=0.0, **plan)
            at_line[lap] = r.heard[before:]
            r.step(1, lap=lap, fraction=0.5, **plan).step(3, lap=lap, fraction=0.85, **plan)
        self.assertEqual({k: v for k, v in at_line.items() if v}, {
            2: ["The plan is to box on lap 8, lap 11 at the latest."], 7: ["Pit window opens next lap."],
            8: ["The pit window is open. Box this lap, box, box. You'd come out around P9."],
            11: ["10 laps to go.", "Last lap of the pit window. Box this lap, box, box."]})
        self.assertEqual(r.heard.count("Box, box."), 2)                                 # before the pit entry of lap 8 and 11

    def test_a_stop(self):
        r = Race()
        plan = dict(total_laps=20, window=(8, 11, 9))
        r.step(lap=7, position=4, **plan).step(lap=8, fraction=0.0, position=4, **plan).step(lap=8, fraction=0.95, pit=1, position=4, **plan)
        r.step(lap=9, fraction=0.0, pit=2, stop_ms=2440, position=9, **plan).step(6, lap=9, fraction=0.1, stops=1, position=9, **plan)
        self.assertEqual((r.said("You're out in P9. The stop took 2.4 seconds."), r.said("dropped")), (1, 0))
        r.step(3, lap=10, stops=1, position=9, **plan).step(3, lap=11, stops=1, position=9, **plan)      # the old plan is still in the data
        self.assertEqual(r.said("Box this lap"), 1)
        self.assertNotIn("box_lap", r.eng.strategy(snap(lap=11, stops=1, **plan)))
        r.step(3, lap=14, stops=1, total_laps=20, window=(15, 17, 8)).step(3, lap=15, stops=1, total_laps=20, window=(15, 17, 8))
        self.assertEqual((r.said("opens next lap"), r.said("Box this lap")), (1, 2))     # and a new one counts
        late = Race().step(lap=10, stops=1, **plan).step(3, lap=11, stops=1, **plan)     # joined after the stop
        self.assertEqual(late.said("box"), 0)

    def test_no_plan(self):
        r = Race()
        for lap in range(1, 6):
            r.step(4, lap=lap, total_laps=5)
        r.step(lap=1, uid=2, session=5, window=(8, 11, 9)).step(4, lap=8, uid=2, session=5, window=(8, 11, 9))
        self.assertEqual(r.said("box") + r.said("pit window"), 0)
        self.assertEqual(Race().step(lap=1, total_laps=5, window=(255, 255, 0)).step(4, lap=2, total_laps=5, window=(255, 255, 0)).said("box"), 0)
        r = Race().step(lap=4, total_laps=5, window=(5, 5, 9)).step(4, lap=5, total_laps=5, window=(5, 5, 9))
        self.assertEqual((r.said("Last lap. Bring it home."), r.said("box")), (1, 0))

    def test_penalties_to_serve(self):
        r = Race().step(lap=3, total_laps=20).step(lap=3, total_laps=20, serve=(1, 0))
        self.assertEqual(r.said("You have a drive-through penalty. Come through the pits to serve it."), 1)
        r.step(lap=4, total_laps=20, serve=(1, 0)).step(lap=4, total_laps=20, fraction=0.9, pit=1).step(4, lap=5, total_laps=20)
        self.assertEqual((r.said("You still have a penalty to serve"), r.said("You're out")), (1, 0))
        self.assertEqual(Race().step(lap=3).step(lap=3, serve=(0, 1)).said("You have a stop-go penalty."), 1)

    def test_safety_car_and_answers(self):
        plan = dict(total_laps=20, window=(8, 11, 9))
        self.assertEqual(Race().step(lap=5, **plan).step(lap=5, safety_car=1, **plan).said("cheap stop"), 1)
        eng = Race().step(lap=5, **plan).eng
        ask = lambda **kw: local_answer("when is my pit window", s := snap(**kw), eng.strategy(s), {})
        self.assertEqual(ask(lap=5, **plan), "The plan is to box on lap 8, lap 11 at the latest. You'd come out around P9.")
        self.assertEqual(ask(lap=5, total_laps=20, window=(8, 8, 0)), "The plan is to box on lap 8.")
        self.assertEqual(ask(lap=9, **plan), "The pit window is open. Box this lap, box, box. You'd come out around P9.")

    def test_reads_every_format(self):
        for fmt in (2024, 2025, 2026):
            s = snap(fmt=fmt, window=(8, 11, 9), stops=2, stop_ms=2440, serve=(0, 1))
            self.assertEqual((s.pit_window, s.pit_rejoin, s.pit_stops, s.pit_stop_ms, s.to_serve), ((8, 11), 9, 2, 2440, "stop-go"))


class NumberTest(unittest.TestCase):
    """1 lap and 2 laps, in whatever is said and in every language."""
    WRONG = r"\b1 (laps|minutes|seconds|warnings|vueltas|tours|giri|voltas|minutos?|minuti|segundos|secondes|secondi|avisos|avertissements)\b" \
            r"|\b[02-9] (lap|minute|second|warning)\b|\b0 laps|\.0 (laps|more|short)"

    def calls(self, plan=None, **change):
        """What is said when something changes, or at the line with these strategy numbers."""
        eng, before = Engineer(CFG), snap(lap=5, total_laps=20)
        eng.update(before, 1)
        eng.burn.extend((2.5, 2.5)), eng.wear_rate.extend((9, 9))
        after = replace(snap(lap=6, total_laps=20, last_ms=83000) if plan else before, **change)
        with mock.patch.object(eng, "strategy", return_value=plan) if plan else contextlib.nullcontext():
            return [c.text for now in range(2, 10) for c in eng.update(after, now)]

    def test_count(self):
        self.assertEqual([count(n, "lap") for n in (1, 0.96, 1.04, 2, 2.0, 1.5, 0.5)],
                         ["1 lap", "1 lap", "1 lap", "2 laps", "2 laps", "1.5 laps", "0.5 laps"])

    def test_laps_left(self):
        ask = lambda togo, **kw: local_answer("how many laps left", replace(snap(), **kw), {"laps_to_go": togo}, {})
        self.assertEqual([ask(t) for t in (7, 2.6, 2, 1.4, 1, 0.4, 0)],
                         ["7 laps to go.", "3 laps to go.", "2 laps to go.", "2 laps to go.", "Last lap.", "Last lap.", "Last lap."])
        self.assertEqual(ask(0, finished=True), "Chequered flag.")

    def test_everything_with_a_number(self):
        for change, text in (({"warnings": 1}, "Track limits. That's 1 warning."), ({"warnings": 2}, "Track limits. That's 2 warnings."),
                             ({"penalties_s": 5}, "Penalty. 5 seconds in total."), ({"rain_in_min": 1}, "Rain expected in about 1 minute.")):
            self.assertIn(text, self.calls(**change))
        for plan, text in (({"laps_until_tyres_worn_out": 1.8}, "Tyres have about 1 lap left in them. Plan to box soon."),
                           ({"laps_until_tyres_worn_out": 0.6}, "Tyres have less than a lap left. Box this lap, box, box."),
                           ({"fuel_margin_laps": -1.0}, "Fuel is short by 1 lap. Lift and coast.")):
            self.assertIn(text, self.calls({"laps_to_go": 8, **plan}))
        self.assertFalse([t for t in self.calls({"laps_to_go": 8, "fuel_margin_laps": -0.04}) if "short" in t])
        said = [t for n in range(1, 4) for change in ("warnings", "penalties_s", "rain_in_min") for t in self.calls(**{change: n})]
        for some in (0, 0.04, 0.5, 0.96, 1, 1.04, 1.8, 2, 3.5):
            said += [t for sign in (1, -1) for t in self.calls({"laps_to_go": 8, "fuel_margin_laps": sign * some, "laps_until_tyres_worn_out": some})]
            for margin in (-1, -0.5, -0.04, 0, 0.04, 1, 1.2):
                plan = {"laps_to_go": 8, "laps_of_fuel": max(some, 0.5), "fuel_margin_laps": margin, "laps_until_tyres_worn_out": some}
                said += [local_answer(q, replace(snap(), rain_in_min=int(some)), plan, {}) for q in ("fuel", "box", "rain")]
            said += [local_answer("laps left", snap(), {"laps_to_go": some}, {}),
                     local_answer("time left", replace(snap(session=5), time_left_s=some), {}, {})]
        self.assertGreater(len(set(said)), 40)
        for lang in ("en", *ORDER):
            missed = io.StringIO()
            with contextlib.redirect_stdout(missed):
                texts = {translate(t, lang) for t in said}
            self.assertEqual(missed.getvalue(), "")
            self.assertEqual([t for t in texts if re.search(self.WRONG, t) or re.search(r"[\[\]{}]", t)], [], lang)
        self.assertEqual(translate("Tyres have about 1 lap left in them. That's 1 warning.", "es"),
                         "A los neumáticos les queda más o menos una vuelta. Llevas un aviso.")
        self.assertEqual(translate("Fuel for 6.5 laps, 0.5 short.", "pt"), "Combustível para 6.5 voltas, faltam 0.5.")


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
        Race.everything = []
        for test in ("test_the_whole_window", "test_a_stop", "test_penalties_to_serve"):
            getattr(PitTest(), test)()
        texts += Race.everything + ["The plan is to box on lap 8."]
        Race.everything = []
        for case, test in ((QualifyingTest, "test_a_whole_session"), (QualifyingTest, "test_a_lap_that_does_not_count"),
                           (QualifyingTest, "test_others_go_faster"), (TimeTrialTest, "test_personal_best_rival_and_restarts"),
                           (EngineerTest, "test_race_news"), (EngineerTest, "test_reaction_comes_right_away"),
                           (EngineerTest, "test_personal_best_in_a_race")):
            getattr(case(), test)()
        texts += Race.everything
        texts += [*SHOUTS, "You're past Becker.", "Becker got past you.", "You're past number 33.", "Number 33 got past you.",
                  "Number 33 is right behind you. 0.9."]
        texts += [local_answer("gap", snap(position=p, names=["xX_S1mon_Xx"] * 22), {}, {}) for p in (1, 5, 20)]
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
        best, bests = {"best_lap_ms": 80300}, {1: 80000, 2: 80200, 3: 80300}
        for s in (snap(session=5, position=3, bests=bests), snap(session=5, position=2, bests={1: 80000, 2: 80300}),
                  snap(session=5, position=1, bests={1: 80300}), snap(session=5, position=19, time_left=40),
                  *(snap(session=18, trial=t) for t in ((80300, 80100, 0), (80300, 80100, 80200), (80300, 80100, 80400)))):
            for q in ("gap", "box", "fuel", "best lap", "time left", "position"):
                texts.append(local_answer(q, s, best, style))
        texts += [f"{name} sector, {how}." for name in ("First", "Second") for how in ("0.2 faster", "0.2 slower", "same as your best")]
        texts += [f"You {what} for 1.2 seconds a lap. {tip}" for what, tips in (("lock the fronts", LOCK_TIP), ("spin the rears", SPIN_TIP))
                  for tip in tips.values()]
        texts += ["Your personal best here is 1:20.1.", "I haven't said anything yet.", "Okay, I'll only tell you the important things.", "Okay, I'm back."]
        texts += ["Copy.", "Loud and clear.", "I didn't see your start."]
        texts += ["Qualifying at Monza.", "Time trial at Monza.", "Your review is ready."]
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
        self.assertEqual(translate("0.1 off P3, 0.4 off P1.", "es"), "A 0.1 de P3, a 0.4 de P1.")
        self.assertEqual(translate("First sector, 0.2 faster.", "fr"), "Premier secteur, 0.2 plus rapide.")
        self.assertEqual(spoken("Tour en 1:23.4, 12 km/h plus lent, 40 m", "fr"),
                         "Tour en 1 23,4, 12 kilomètres heure plus lent, 40 mètres")
        self.assertEqual(translate("Nice, 1:23.1, that's your best so far. You're P4. 1 lap to go.", "nl").replace("1 lap to go.", ""),
                         "Mooi, 1:23.1, je beste tot nu toe. Je staat P4. ")
        self.assertEqual(translate("We have front left wing damage and DRS fault.", "nl"), "We hebben schade: linker voorvleugel en een DRS-storing.")
        self.assertEqual(translate("Next corner, brake 20 m later.", "nl"), "Volgende bocht, rem 20 m later.")
        self.assertEqual(spoken("Safety car, safety car. Virtual safety car. Ronde 1:05.4", "nl"),
                         "seefti kar, seefti kar. vurtjoewel seefti kar. Ronde 1 0 5,4")
        self.assertEqual(spoken("Safety car.", "en"), "Safety car.")

    def test_understands_questions(self):
        f1 = snap()
        for lang, fuel, soft, should in (
                ("es", "¿Cómo voy de combustible?", "Cambia a neumáticos blandos", "¿Debo cambiar a blandos?"),
                ("fr", "Combien de carburant ?", "Mets les pneus tendres", "Est-ce que je dois mettre les tendres ?"),
                ("it", "Quanto carburante ho?", "Cambia le gomme, metti le morbide", "Devo mettere le morbide?"),
                ("pt", "Quanto combustível eu tenho?", "Troca para pneus macios", "Devo trocar para macios?"),
                ("nl", "Hoeveel brandstof heb ik?", "Wissel naar softs", "Moet ik naar softs wisselen?")):
            self.assertIn("fuel", keywords(fuel, lang).split())
            self.assertIn("set soft tyres", tyre_request(soft, f1, lang), lang)
            self.assertIsNone(tyre_request(should, f1, lang), lang)
            self.assertIn("record", keywords({"es": "¿Cuál es mi mejor vuelta?", "fr": "Mon meilleur tour ?", "it": "Il mio miglior giro?",
                                              "pt": "Qual é minha melhor volta?", "nl": "Wat is mijn beste ronde?"}[lang], lang).split())
            self.assertIn(GAME_PHRASES[lang]["soft"], translate(tyre_request(soft, f1, lang), lang))
            self.assertIn("check the pit menu", tyre_request(GAME_PHRASES[lang]["inter"], f1, lang))
            self.assertTrue(voices_for(lang))
            self.assertEqual(set(HEARD[lang]), set(HEARD["es"]))


class DutchVoiceTest(unittest.TestCase):
    def speaker(self, name):
        s = Speaker.__new__(Speaker)
        s.settings, s.kokoro, s.dutch, s.next_try, s.status, s.making = {"name": name, "speed": 1.1}, None, {}, 0.0, "", threading.Lock()
        return s

    def test_only_loads_what_is_chosen(self):
        s, made = self.speaker("bm_george"), []

        def voice(name, folder, progress):
            made.append(name)
            return SimpleNamespace(create=lambda sentence, speed: (name, sentence, speed))
        with mock.patch("voice.DutchVoice", side_effect=voice):
            self.assertFalse(s._can_speak())
            s.kokoro = object()
            self.assertTrue(s._can_speak())
            self.assertEqual(made, [])                                  # nobody asked for Dutch
            for name in ("nm_pim", "nf_nathalie", "nm_pim"):
                s.settings["name"] = name
                self.assertTrue(s._can_speak())
                self.assertEqual(s.synthesize("Auto links."), ((name, "Auto links.", 1.1), 24000))
        self.assertEqual(made, ["nm_pim", "nf_nathalie"])

    def test_without_internet(self):
        s = self.speaker("nm_pim")
        with mock.patch("voice.DutchVoice", side_effect=OSError("offline")) as voice, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual([s._can_speak() for _ in range(5)], [False] * 5)
            self.assertEqual(voice.call_count, 1)                       # and again a minute later
            self.assertIn("text only", s.status)
            s.next_try = 0
            voice.side_effect = None
            self.assertTrue(s._can_speak())
        self.assertEqual(s.status, "")

    def test_makes_sound(self):
        """Everything but the voice file itself: what it's asked to say, and the sound that comes out."""
        asked = {}

        def run(_, given):
            asked.update(given)
            t = np.arange(22050) / 22050
            return [(0.25 * np.sin(2 * np.pi * 441 * t)).astype("float32").reshape(1, 1, -1)]
        d = DutchVoice.__new__(DutchVoice)
        d.about = {"phoneme_id_map": {"a": [14], "b": [15], ".": [10]}, "inference": {"noise_scale": 0.5, "length_scale": 1.0, "noise_w": 0.333}}
        d.sounds, d.model, d.louder = SimpleNamespace(phonemize=lambda texts, strip: ["ab?."]), SimpleNamespace(run=run), 2.0
        sound = d.create("Ab.", 1.25)
        self.assertEqual(asked["input"].tolist(), [[1, 0, 14, 0, 15, 0, 10, 0, 2]])
        self.assertAlmostEqual(float(asked["scales"][1]), 0.8, places=5)
        self.assertEqual(len(sound), 24000)                             # still a second, at the speed of the other voices
        self.assertAlmostEqual(float(np.abs(sound[2000:-2000]).max()), 0.5, delta=0.01)
        self.assertAlmostEqual(int(np.abs(np.fft.rfft(sound)).argmax()), 441, delta=1)

    def test_every_dutch_voice_has_a_file(self):
        self.assertEqual(set(voices_for("nl")), set(FILES))


class ButtonTest(unittest.TestCase):
    def test_names(self):
        with mock.patch("voice._joy_maker", return_value=0):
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
        def drive(session=None, tyres_out=0, **kw):
            for k, v in dict(session=session, **kw).items():
                if v is not None:
                    setattr(g, k, v)
            g.packetId += 1
            p.numberOfTyresOut = tyres_out
            maps[0][:ctypes.sizeof(g)], maps[1][:ctypes.sizeof(p)] = bytes(g), bytes(p)
            s = src.poll()
            return s.lap_type, s.lap_invalid, src.samples.pop().note
        # Qualifying: out of the pits, over the line with the same lap count, then a lap with all four tyres off.
        self.assertEqual(drive(1, completedLaps=0, isInPit=1, normalizedCarPosition=0.97, iCurrentTime=0, iBestTime=0), ("", False, "pit stop"))
        self.assertEqual(drive(isInPit=0, isInPitLane=1, normalizedCarPosition=0.02), ("", False, "pit stop"))
        self.assertEqual(drive(isInPitLane=0, normalizedCarPosition=0.1, iCurrentTime=9000), ("out lap", False, "out lap"))
        self.assertEqual(drive(normalizedCarPosition=0.99, iCurrentTime=90000), ("out lap", False, "out lap"))
        self.assertEqual(drive(normalizedCarPosition=0.01, iCurrentTime=500), ("", False, ""))
        self.assertEqual(drive(tyres_out=4, normalizedCarPosition=0.3, iCurrentTime=30000), ("", True, "not valid"))
        self.assertEqual(drive(normalizedCarPosition=0.5, iCurrentTime=50000), ("", True, "not valid"))
        self.assertEqual(drive(normalizedCarPosition=0.0, iCurrentTime=100, completedLaps=1), ("", False, ""))
        drive(iBestTime=95000)
        self.assertEqual(src.poll().best_ms, 95000)
        src.samples.clear()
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
