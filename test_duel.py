"""When your engineer says to attack or defend. Run: python -m unittest"""
import contextlib
import io
import json
import re
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

import duel
from brain import local_answer
from duel import Duel, places_to_pass
from engineer import Engineer
from language import HEARD, ORDER, QUESTIONS, keywords, translate
from sim import DEMO_LAPS, FIGHTS, NAMES, at_time, demo_gaps, make_lap, packets
from telemetry import F1Decoder

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))
LAP = make_lap()
SECONDS = LAP["t"][-1] / 1000
PEOPLE = ("ANN", "BO", "CEES", "ME", "DE VRIES", "EVA") + ("X",) * 14        # you're the fourth car, and P5 behind De Vries


def stored(lap=LAP, number=1):
    return {"lap": number, "ms": int(lap["t"][-1]), "note": "", "t": lap["t"], "v": lap["speed"],
            "th": 100 * lap["throttle"], "br": 100 * lap["brake"]}


def session(*laps):
    return {"length": 5000, "laps": list(laps) or [stored()]}


def snap(**kw):
    decoder = F1Decoder()
    for packet in packets(**{"names": PEOPLE, "total_laps": 30, **kw}):
        decoder.feed(packet)
    return decoder.snapshot()


class Track:
    """Drives whole laps with someone in front of you or behind you, and keeps what is said and when."""

    def __init__(self, learned=True):
        self.duel, self.heard, self.when, self.busy = Duel(), [], [], []
        self.duel.update(snap(lap=1), togo=20)
        if learned:
            self.duel.learn(session())

    def drive(self, laps, step=0.5, togo=20, beside=False, boxing=False, change=None, **kw):
        for lap in laps:
            for second in np.arange(0, SECONDS, step):
                state = snap(lap=lap, **{"gap_ahead_ms": 5000, "gap_behind_ms": 5000, **at_time(LAP, 1000 * second), **kw})
                state = replace(state, clock=lap * SECONDS + second, **(change or {}))
                said = [text for text, _, _ in self.duel.update(state, beside, boxing, togo)]
                self.heard += said
                self.when += [second] * len(said)
                self.busy.append((second, self.duel.busy))
        return self


class PlacesTest(unittest.TestCase):
    def test_long_straights_into_hard_braking(self):
        places = places_to_pass(stored(), 10)
        self.assertEqual([corner for _, corner, _ in places], [1, 8, 4])
        for at, corner, before in places:
            with self.subTest(corner=corner):
                self.assertGreater(LAP["speed"][at - 2] - LAP["speed"][at:at + 25].min(), 80)
        self.assertEqual(places[0][2], 451)                             # the run to the first corner starts before the line

    def test_nothing_to_find(self):
        slow = {**LAP, "speed": np.full(501, 90.0), "brake": np.zeros(501)}
        self.assertEqual(places_to_pass(stored(slow), 10), [])
        track = Track(learned=False)
        track.duel.learn(session({**stored(), "note": "pit stop"}))
        self.assertEqual(track.drive((2,), gap_ahead_ms=300).heard, [])

    def test_the_best_lap_counts(self):
        track = Track()
        track.duel.learn(session(stored(), stored(make_lap(DEMO_LAPS[4]), 2)))
        self.assertAlmostEqual(track.duel.clock[-1], SECONDS, 1)


class MomentTest(unittest.TestCase):
    def test_attack_just_before_you_brake(self):
        track = Track().drive((2, 3, 4, 5), gap_ahead_ms=500)
        self.assertEqual(track.heard, ["Attack into the next corner."] * 2)     # not every lap
        brakes = [LAP["t"][at] / 1000 for at, _, _ in track.duel.places]
        for second in track.when:
            left = min((b - second) % SECONDS for b in brakes)
            self.assertTrue(3 <= left <= 5.5, left)
        busy = [second for second, busy in track.busy if busy]
        self.assertTrue(busy and all(min((b - s) % SECONDS for b in brakes) <= 9.5 for s in busy))

    def test_close_enough(self):
        for gap, kw, said in ((700, {}, 0), (900, {"drs": 1}, 1), (1100, {"drs": 1}, 0)):
            with self.subTest(gap=gap, **kw):
                self.assertEqual(len(Track().drive((2,), gap_ahead_ms=gap, **kw).heard), said)
        self.assertEqual(len(Track().drive((2,), gap_ahead_ms=900, change={"overtake_ready": True}).heard), 1)

    def test_defend(self):
        said = ["Defend into the next corner, cover the inside."]
        self.assertEqual(Track().drive((2,), gap_behind_ms=400).heard, said)
        self.assertEqual(Track().drive((2,), gap_behind_ms=700).heard, [])
        self.assertEqual(Track().drive((2,), gap_behind_ms=700, cars={5: {"drs": 1}}).heard, said)

    def test_the_closest_one_first(self):
        self.assertEqual(Track().drive((2,), gap_ahead_ms=500, gap_behind_ms=300).heard[0], "Defend into the next corner, cover the inside.")
        self.assertEqual(Track().drive((2,), gap_ahead_ms=200, gap_behind_ms=400).heard[0], "Attack into the next corner.")
        both = Track().drive((2,), gap_ahead_ms=300, gap_behind_ms=300)
        self.assertTrue(all(b - a > 14 for a, b in zip(both.when, both.when[1:])))      # never both on one straight

    def test_battery(self):
        track = Track().drive((2, 3), gap_ahead_ms=500, ers=200_000.0)
        self.assertEqual(track.heard, ["Your battery is low. Charge it first, then attack."])
        self.assertEqual(Track().drive((2,), gap_ahead_ms=500, ers=200_000.0, drs=1).heard, ["Attack into the next corner."])

    def test_when_to_stay_quiet(self):
        near = dict(gap_ahead_ms=400, gap_behind_ms=400)
        for kw in (dict(safety_car=1), dict(pit=1), dict(finished=True), dict(session=5), dict(session=18), dict(beside=True), dict(boxing=True),
                   dict(change={"flag": "yellow"}), dict(change={"flag": "blue"})):
            with self.subTest(**kw):
                track = Track().drive((2,), **near, **kw)
                self.assertEqual(track.heard, [])
        self.assertTrue(Track().drive((2,), **near, flag=1).heard)                      # a green flag is fine
        self.assertEqual(Track().drive((1,), **near).heard, [])                         # the first lap
        self.assertEqual(Track().drive((2,), change={"gap_ahead_s": None, "gap_behind_s": None}).heard, [])

    def test_flashback_and_a_new_race(self):
        track = Track().drive((2, 3), gap_ahead_ms=500)
        track.drive((2,), gap_ahead_ms=500)
        self.assertEqual(track.heard, ["Attack into the next corner."] * 2)
        track.duel.update(snap(uid=2, lap=2))
        self.assertEqual((track.duel.places, track.duel.clock), ([], None))


class TrendTest(unittest.TestCase):
    def laps(self, ahead=None, behind=None, start=2, togo=20, **kw):
        """Only the moment after the line, for a list of gaps in seconds."""
        track = Track(learned=False)
        for lap, gap in enumerate(ahead or behind, start):
            for fraction in (0.01, 0.06, 0.1, 0.5):
                state = snap(lap=lap, fraction=fraction, gap_ahead_ms=int(1000 * (gap if ahead else 9)), gap_behind_ms=int(1000 * (gap if behind else 9)), **kw)
                track.heard += [text for text, _, _ in track.duel.update(state, togo=togo - lap)]
        self.duel = track.duel
        return track.heard

    def test_catching(self):
        self.assertEqual(self.laps(ahead=(4.0, 3.5)), [])
        self.assertEqual(self.laps(ahead=(4.0, 3.5, 3.0, 2.5)), ["You're catching De Vries, 0.5 a lap. You'll be there in about 5 laps."])
        self.assertEqual(self.duel.facts(), {"catching_car_ahead_s_per_lap": 0.5})
        self.assertEqual(self.laps(ahead=(4.0, 3.5, 3.0), cars={4: {"age": 14}})[0].split(". ")[-1], "Their tyres are 10 laps older than yours.")
        self.assertEqual(self.laps(ahead=(3.0, 2.0, 1.2), cars={4: {"age": 7}}), ["You're catching De Vries, 0.9 a lap. You'll be there in about 1 lap."])
        self.assertIn("You're catching the car ahead, 0.5 a lap.", self.laps(ahead=(4.0, 3.5, 3.0), names=["Player"] * 20)[0])

    def test_being_caught(self):
        self.assertEqual(self.laps(behind=(3.0, 2.4, 1.8)), ["Eva is catching you, 0.6 a lap. They'll be here in about 2 laps."])
        self.assertEqual(self.laps(behind=(3.0, 2.4, 1.8), cars={5: {"age": 0}}), ["Eva is catching you, 0.6 a lap. They'll be here in about 2 laps."])
        self.assertIn("The car behind is catching you", self.laps(behind=(3.0, 2.4, 1.8), names=["Player"] * 20)[0])

    def test_not_worth_saying(self):
        for gaps in ((3.0, 3.1, 2.4, 2.6), (3.0, 2.95, 2.9), (9.0, 8.5, 8.0), (2.0, 1.4, 0.8), (3.0, 3.5, 4.0)):
            with self.subTest(gaps=gaps):
                self.assertEqual(self.laps(ahead=gaps), [])
        self.assertEqual(self.duel.facts(), {"catching_car_ahead_s_per_lap": -0.5})
        self.assertEqual(self.laps(ahead=(4.0, 3.5, 3.0), togo=6), [])                  # you won't get there before the flag
        self.assertEqual(self.laps(ahead=(4.0, 3.5, 3.0), safety_car=1), [])

    def test_somebody_else(self):
        track = Track(learned=False)
        for lap, (gap, position) in enumerate(((4.0, 5), (3.4, 5), (2.8, 6), (2.2, 6)), 2):     # you lost a place, so it's another car
            track.heard += [t for t, _, _ in track.duel.update(snap(lap=lap, fraction=0.06, gap_ahead_ms=int(1000 * gap), position=position), togo=20)]
        self.assertEqual(track.heard, [])

    def test_boxing(self):
        track, at = Track(learned=False), dict(lap=5, fraction=0.95)
        hear = lambda **kw: [t for t, _, _ in track.duel.update(snap(**{**at, **kw}), togo=20)]
        self.assertEqual(hear(), [])
        self.assertEqual(hear(cars={4: {"pit": 1}}), ["De Vries is boxing. Push now."])
        self.assertEqual(hear(cars={4: {"pit": 1}}), [])
        self.assertEqual(hear(cars={5: {"pit": 1}}), ["Eva behind you is boxing. Push now to stay ahead."])
        self.assertEqual(hear(pit=1, cars={4: {"pit": 1}}), [])


class AnswerTest(unittest.TestCase):
    REPORT = {"tips": [], "changes": [], "verdict": "", "laps": 1, "needed": 3, "review": "Review."}

    def ask(self, question, state, plan=None):
        return local_answer(question, state, plan or {}, self.REPORT)

    def test_should_i(self):
        catching = {"catching_car_ahead_s_per_lap": 0.4, "best_corner_to_pass": 5}
        self.assertEqual(self.ask("should I attack", snap(gap_ahead_ms=800), catching),
                         "Attack. De Vries is 0.8 seconds ahead. You're catching them, 0.4 a lap. Your best chance to pass is into corner 5.")
        self.assertEqual(self.ask("can I overtake", snap(gap_ahead_ms=2500), {"catching_car_ahead_s_per_lap": -0.3}),
                         "Not yet. De Vries is 2.5 seconds ahead. They're pulling away, 0.3 a lap.")
        self.assertEqual(self.ask("should I defend", snap(gap_behind_ms=600), {"car_behind_catching_s_per_lap": 0.5}),
                         "Defend. Eva is 0.6 seconds behind. They're catching you, 0.5 a lap.")
        self.assertEqual(self.ask("should I attack", snap(position=1, gap_behind_ms=3000)), "Nobody ahead. Ann is 3.0 seconds behind.")
        self.assertEqual(self.ask("should I attack", snap(gap_ahead_ms=800, names=["Player"] * 20)), "Attack. 0.8 to the car ahead.")
        self.assertEqual(self.ask("should I attack", snap(session=5)), "Save that for the race.")
        self.assertEqual(self.ask("should I attack", replace(snap(), gap_ahead_s=None, gap_behind_s=None)), "There's nobody close enough to fight.")
        self.assertEqual(self.ask("should I attack", replace(snap(), game="Forza", missing=("gaps",))), "Forza doesn't give me gaps.")

    def test_in_every_language(self):
        questions = {"en": ("Should I attack?", "Should I defend?"), "es": ("¿Ataco?", "¿Debo defender?"), "fr": ("J'attaque ?", "Je défends ?"),
                     "it": ("Attacco?", "Mi difendo?"), "pt": ("Eu ataco?", "Eu defendo?"), "nl": ("Moet ik aanvallen?", "Moet ik verdedigen?")}
        for lang, asked in questions.items():
            for question in asked:
                with self.subTest(question=question):
                    self.assertIn("De Vries is 0.8", self.ask(keywords(question, lang), snap(gap_ahead_ms=800)))
        self.assertEqual({lang for lang in HEARD if not {"attack", "defend"} <= set(HEARD[lang])}, set())
        other = {q for lang in QUESTIONS for q in QUESTIONS[lang] if {"attack", "defend", "overtake"} & set(keywords(q, lang).lower().replace("?", "").split())}
        self.assertEqual(other, {q for lang in questions for q in QUESTIONS[lang] if re.search(r"(?i)at+a[cq]|overtake|d[eé]f|dif|aanval|verded", q)})

    def test_every_sentence_is_translated(self):
        source = Path(duel.__file__).read_text(encoding="utf-8")
        texts = ["De Vries is boxing. Push now.", "The car behind is boxing.", "Eva behind you is boxing. Push now to stay ahead.",
                 "You're catching De Vries, 0.5 a lap. You'll be there in about 5 laps. Their tyres are 10 laps older than yours.",
                 "You're catching the car ahead, 0.5 a lap. You'll be there in about 1 lap.",
                 "Eva is catching you, 0.6 a lap. They'll be here in about 2 laps. Their tyres are 6 laps fresher than yours.",
                 "The car behind is catching you, 0.6 a lap. They'll be here in about 1 lap.", "Number 14 is catching you, 0.6 a lap.",
                 "Defend. Eva is 0.6 seconds behind. They're catching you, 0.5 a lap.", "Not yet. They're pulling away, 0.3 a lap.",
                 "Attack. You're catching them, 0.4 a lap. Your best chance to pass is into corner 5."]
        texts += re.findall(r'(?:text = "\w+", snap\.car_\w+, |return )"([A-Z][^"{]+\.)"', source)
        self.assertGreater(len(texts), 14)
        for lang in ORDER:
            for text in texts:
                said = io.StringIO()
                with contextlib.redirect_stdout(said):
                    done = translate(text, lang)
                self.assertEqual(said.getvalue(), "", f"{lang}: {text}")
                self.assertFalse(re.search(r"[{}\[\]]|\b(?:the|your|they|lap)\b", done), done)
        self.assertEqual(translate("You're catching De Vries, 0.5 a lap. You'll be there in about 1 lap.", "nl"),
                         "Je loopt in op De Vries, 0.5 per ronde. Je bent er over ongeveer 1 ronde.")
        self.assertEqual(translate("You're catching the car ahead, 0.5 a lap.", "nl"), "Je haalt de auto voor je in, 0.5 per ronde.")


class DemoTest(unittest.TestCase):
    def test_the_demo_race_has_it_all(self):
        laps, now, heard, engineer = [make_lap(m) for m in DEMO_LAPS], Duel(), [], Engineer(CFG)
        times = [int(l["t"][-1]) for l in laps]
        for i in range(8 * 320):
            t = i / 320
            done, ms = int(t), t % 1 * laps[int(t)]["t"][-1]
            if i % 320 == 0 and done:
                now.learn(session(*(stored(l, n) for n, l in enumerate(laps[:done], 1))))
            position = 5 if t < 1.5 else 4 if t <= 6 else 6 if t < 6.6 else 5
            state = snap(lap=done + 1, total_laps=8, position=position, names=NAMES, cars={2: {"age": 9}}, pit=int(5.95 < t < 6.05),
                         safety_car=int(4.2 < t < 4.7), **demo_gaps(t), **at_time(laps[done], ms))
            beside = any(abs(float(np.interp(t, when, ahead))) < 0.06 for when, ahead, _ in FIGHTS.values())
            heard += [(round(t, 1), text) for text, _, _ in now.update(replace(state, clock=(sum(times[:done]) + ms) / 1000), beside,
                                                                       togo=engineer.laps_to_go(state))]
        self.assertEqual(heard, [
            (1.3, "Attack into the next corner."),
            (2.3, "Defend into the next corner, cover the inside."),
            (4.0, "You're catching Okafor, 0.7 a lap. You'll be there in about 2 laps. Their tyres are 5 laps older than yours."),
            (6.3, "Attack into the next corner.")])


if __name__ == "__main__":
    unittest.main()
