"""The car radar and the spotter: is left really left in every game, and does it say the right thing? Run: python -m unittest"""
import json
import math
import queue
import struct
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import games as G
import settings
import voice
from engineer import Engineer
from language import ORDER, translate
from sim import FIGHTS, make_lap, on_track, packets
from spotter import SHOUTS, Spotter
from telemetry import F1Decoder, Snapshot, around
from test_games import FAKES, old_packets, put, race

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))
OTHERS = {"right": (3.0, 2.0), "left": (-3.5, -20.0)}           # metres to the right, metres ahead


class DirectionTest(unittest.TestCase):
    """Drives in every direction with one car on the right and one behind on the left.

    What front and right are in each game's own numbers, as (x, z) at an angle, comes from CrewChief and the games' own descriptions."""

    # game: (front, right)
    AXES = {
        "r3e": (lambda a: (-math.sin(a), -math.cos(a)), lambda a: (-math.cos(a), math.sin(a))),
        "ams2": (lambda a: (-math.sin(a), -math.cos(a)), lambda a: (-math.cos(a), math.sin(a))),
        "acc": (lambda a: (-math.sin(a), math.cos(a)), lambda a: (-math.cos(a), -math.sin(a))),
        "evo": (lambda a: (-math.sin(a), math.cos(a)), lambda a: (-math.cos(a), -math.sin(a))),
        "rf2": (lambda a: (-math.sin(a), -math.cos(a)), lambda a: (-math.cos(a), math.sin(a))),
        "lmu": (lambda a: (-math.sin(a), -math.cos(a)), lambda a: (-math.cos(a), math.sin(a))),
    }

    def show(self, game, fake, angle, me, others):
        """Write the direction and the others into the game's memory, after the fake game wrote its own car."""
        spots = [(x, 2.0, z) for x, z in others.values()]
        if game == "r3e":
            put(fake.memory.data, G.R3E, yaw=angle, clock=time.monotonic())
            for i, spot in enumerate(spots):
                put(fake.memory.data, G.R3E_CAR, 2012 + 328 * (8 + i), id=50 + i, spot=spot)
            for i in [i for i in range(16) if i not in (8, 9)]:
                put(fake.memory.data, G.R3E_CAR, 2012 + 328 * i, spot=(5000.0, 0.0, 5000.0))
            fake.memory.show()
        elif game == "ams2":
            put(fake.memory.data, G.AMS2, turned=(0.0, angle, 0.0))
            for i, spot in enumerate(spots):
                put(fake.memory.data, G.AMS2_CAR, 28 + 100 * i, place=spot)
            fake.memory.show()
        elif game in ("acc", "evo"):
            places = [*spots[0], *me, *spots[1]]
            put(fake.pages["graphics"].data, G.ACC if game == "acc" else G.EVO, places=tuple(places) + (0.0,) * (180 - len(places)))
            put(fake.pages["physics"].data, G.ACC_CAR, heading=angle)
            for page in fake.pages.values():
                page.show()
        else:
            info, cars, wheels = fake.at
            for i, (car, spot) in enumerate(zip((3, 5, 7), (*spots, me))):
                put(fake.race.data, G.RF_OTHER, cars + 584 * (0, 2, 1)[i], id=car)
                put(fake.cars.data, G.RF_SPOT, wheels + 1888 * i, id=car, place=spot)
            # The car's own x points left and its z out of the back. One row of numbers for each direction of the world.
            put(fake.cars.data, G.RF_WHEELS, wheels + 2 * 1888, side=(math.cos(angle), 0.0, math.sin(angle)), back=(-math.sin(angle), 0.0, math.cos(angle)))
            fake.race.show()
            fake.cars.show()

    def drive(self, game, backwards=False):
        fake, (front, right) = FAKES[game](), self.AXES[game]
        state = next(s for s in race() if s.lap == 2 and s.fraction > 0.3)
        for angle in np.radians((10, 100, 190, 280, 350)):
            fx, fz = front(angle)
            rx, rz = right(angle)
            for step in range(12):
                x, z = 300 + 4 * step * fx, -200 + 4 * step * fz
                state.x, state.y, state.now, state.fraction = x, z, state.now + 50, state.fraction + 0.0005
                if hasattr(fake, "clock"):
                    fake.tick = 0                            # so every step has fresh race data
                fake.show(state)
                others = {k: (x + r * rx + a * fx, z + r * rz + a * fz) for k, (r, a) in OTHERS.items()}
                self.show(game, fake, angle + (math.pi if backwards else 0), (x, 2.0, z), others)
                snap = fake.source.poll()
            fake.source.samples.clear()
            yield math.degrees(angle), snap

    def test_left_is_left_in_every_game(self):
        for game in self.AXES:
            for angle, snap in self.drive(game):
                with self.subTest(game=game, angle=round(angle)):
                    seen = sorted(((c.right, c.ahead) for c in snap.near), reverse=True)
                    self.assertEqual(len(seen), 2)
                    np.testing.assert_allclose(seen, list(OTHERS.values()), atol=0.05)

    def test_f1_in_every_year(self):
        for fmt in (2024, 2025, 2026):
            decoder = F1Decoder()
            for angle in np.radians((0, 80, 170, 260)):
                fx, fz = math.sin(angle), math.cos(angle)        # its own numbers say which way the car points, and right is (-z, x)
                near = {car: (50 + r * -fz + a * fx, 60 + r * fx + a * fz) for car, (r, a) in zip((5, 6), OTHERS.values())}
                for packet in packets(fmt, x=50.0, y=60.0, nose=(fx, fz), near=near, speed=210, t=5.0):
                    decoder.feed(packet)
                snap = decoder.snapshot()
                with self.subTest(year=fmt, angle=round(math.degrees(angle))):
                    self.assertEqual([c.who for c in snap.near], [5, 6])
                    np.testing.assert_allclose([(c.right, c.ahead) for c in snap.near], list(OTHERS.values()), atol=0.05)
                    self.assertEqual((snap.speed, snap.clock), (210, 5.0))
                    np.testing.assert_allclose(snap.place, (50, 60))

    def test_older_f1_games(self):
        for fmt in (2020, 2021, 2022, 2023):
            decoder, head = F1Decoder(), 29 if fmt == 2023 else 24
            for packet in map(bytearray, old_packets(fmt)):
                if packet[6 if fmt == 2023 else 5] == 0:         # where everyone is. You're at 12, 34 and drive to the east
                    cars = [struct.unpack_from("<3f", packet, head + 60 * i) for i in range(20)]
                    me = cars.index((12.0, 0.0, 34.0))
                    for i, (x, y) in {me: (12.0, 34.0), (me + 1) % 20: (14.0, 37.0), (me + 2) % 20: (-8.0, 30.5)}.items():
                        struct.pack_into("<6f3h", packet, head + 60 * i, x, 0.0, y, 0.0, 0.0, 0.0, 32767, 0, 0)
                decoder.feed(bytes(packet))
            seen = sorted(((round(c.right, 1), round(c.ahead, 1)) for c in decoder.snapshot().near), reverse=True)
            self.assertEqual(seen, list(OTHERS.values()), fmt)

    def test_ghosts_and_empty_seats_are_not_cars(self):
        decoder = F1Decoder()
        for packet in packets(session=18, x=50.0, y=60.0, near={5: (52.0, 60.0)}, trial=(0, 0, 0)):
            decoder.feed(packet)
        self.assertEqual(decoder.snapshot().near, ())            # time trial
        decoder = F1Decoder()
        for packet in packets(x=50.0, y=60.0):                   # nobody else has a place yet
            decoder.feed(packet)
        self.assertEqual(decoder.snapshot().near, ())

    def test_bridge(self):
        self.assertEqual(around((0, 0, 0), (0, -1), [("above", 3, 0, 9), ("beside", 3, 0, 1), ("far", 900, 0, 0)])[0].who, "beside")
        self.assertEqual(len(around((0, 0, 0), (0, -1), [("above", 3, 0, 9), ("beside", 3, 0, 1), ("far", 900, 0, 0)])), 1)
        self.assertEqual(around((0, 0, 0), (0, 0), [("beside", 3, 0, 1)]), ())

    def test_iracing(self):
        values = {"CarIdxLapDistPct": "4f", "CarIdxOnPitRoad": "4?", "CarLeftRight": "i", "SessionTime": "d"}
        with mock.patch.dict(FAKES["iracing"].VALUES, values):
            fake = FAKES["iracing"]()
        state = next(s for s in race() if s.lap == 2 and s.fraction > 0.3)
        def look(mine, others, side, pits=(False,) * 4):
            state.fraction, state.now = mine, state.now + 100
            for turn in range(3):
                for name, value in dict(CarIdxLapDistPct=(others[0], mine, others[1], -1.0), CarIdxOnPitRoad=pits, CarLeftRight=side, SessionTime=1.0).items():
                    at, code = fake.where[name]
                    struct.pack_into("<" + code, fake.memory.data, fake.values_at[turn] + at, *(value if isinstance(value, tuple) else (value,)))
            fake.show(state)
            return [(c.who, round(c.right), round(c.ahead)) for c in fake.source.poll().near]
        self.assertEqual(look(0.5, (0.5004, 0.496), 2), [(0, -3, 2), (2, 0, -20)])            # one on the left, the other 20 m behind
        self.assertEqual(look(0.5, (0.5004, 0.4998), 4), [(2, -3, -1), (0, 3, 2)])            # both sides
        self.assertEqual(look(0.001, (0.999, 0.3), 1), [(0, 0, -10)])                         # over the line
        self.assertEqual(look(0.5, (0.5004, 0.496), 1, (True, False, False, False)), [(2, 0, -20)])

    def test_nose_the_wrong_way_round_corrects_itself(self):
        for angle, snap in self.drive("r3e", backwards=True):
            for car in snap.near:
                self.assertEqual(car.ahead > 0, car.x and abs(car.ahead) < 5)


class Track:
    """You on a road, with others at a distance and a side you choose. Ten times a second."""

    def __init__(self, speed=lambda t: 60.0, bend=0.0):
        self.spotter, self.t, self.said = Spotter(), 100.0, []
        self.speed, self.bend, self.way = speed, bend, 0.0       # metres you've driven
        self.trip = [(self.t - 20 + i / 10, 0.0) for i in range(200)]

    def road(self, way):
        """(x, y, nose) this far along. A bend is a circle, 0 is a straight."""
        if not self.bend:
            return way, 0.0, (1.0, 0.0)
        a = way / self.bend
        return self.bend * math.sin(a), self.bend * (1 - math.cos(a)), (math.cos(a), math.sin(a))

    def drive(self, seconds, others=lambda t: {}, step=0.1, **more):
        """others: {name: (metres ahead along the road, metres to the right)} at a time from the start of this call."""
        for i in range(round(seconds / step)):
            self.t += step
            self.way += self.speed(self.t - 100) * step
            x, y, nose = self.road(self.way)
            cars = []
            for who, (ahead, right) in others(i * step).items():
                cx, cy, (fx, fy) = self.road(self.way + ahead)
                cars.append((who, cx - right * fy, cy + right * fx, 0.0))
            snap = Snapshot(**{**BASE, "clock": self.t, "speed": self.speed(self.t - 100) * 3.6, "place": (x, y),
                               "near": around((x, y, 0.0), nose, cars), **more})
            if text := self.spotter.update(snap):
                self.said.append(text)
        return self

    @property
    def colours(self):
        return {who: colour for who, _, _, colour, _ in self.spotter.cars}


def _base():
    decoder = F1Decoder()
    for packet in packets(x=1.0, y=1.0):
        decoder.feed(packet)
    return {**decoder.snapshot().__dict__}


BASE = _base()


class SpotterTest(unittest.TestCase):
    def test_beside_and_clear(self):
        for side, name in ((-3, "left"), (3, "right")):
            track = Track().drive(20).drive(4, lambda t: {"A": (12 - 3 * t, side)}).drive(4, lambda t: {"A": (-3 * t, side)}).drive(2)
            self.assertEqual([s for s in track.said if "ast" not in s], [f"Car {name}.", "Clear."])

    def test_three_wide(self):
        track = Track().drive(20).drive(1, lambda t: {"A": (0, -3)}).drive(1, lambda t: {"A": (0, -3), "B": (1, 3.5)}).drive(1, lambda t: {"B": (1, 3.5)}).drive(1)
        self.assertEqual(track.said, ["Car left.", "Three wide, you're in the middle.", "Clear left.", "Clear."])

    def test_still_there_and_no_flicker(self):
        track = Track().drive(20).drive(8, lambda t: {"A": (4.7 + 0.3 * math.sin(9 * t), 3)})       # right on the edge
        self.assertEqual(track.said, ["Car right."])
        track = Track().drive(20).drive(12, lambda t: {"A": (5.5 * math.sin(6 * t), 3)})            # a fight going back and forth
        self.assertEqual(track.said, ["Car right."])
        track = Track().drive(20).drive(0.1, lambda t: {"A": (0, 3)}).drive(2)                      # one odd number from the game
        self.assertEqual(track.said, [])

    def test_quiet_when_it_does_not_matter(self):
        for more in ({"in_pit": True}, {"finished": True}, {"safety_car": "safety car"}):
            self.assertEqual(Track().drive(20, **more).drive(3, lambda t: {"A": (0, 3)}, **more).said, [], more)
        self.assertEqual(Track(lambda t: 8.0).drive(20).drive(3, lambda t: {"A": (0, 3)}).said, [])
        self.assertEqual(Track().drive(20).drive(3, lambda t: {"A": (0, 14)}).said, [])                    # other side of a wide road

    def test_standing_still(self):
        s, near = Spotter(), around((0.0, 0.0, 0.0), (0.0, 1.0), [(1, 2.0, -30.0, 0.0)])
        for i in range(400):                            # half a minute on the same spot, with someone behind you
            s.update(Snapshot("F1", 1, "race", clock=i * 0.08, speed=0.0, place=(0.0, 0.0), near=near))
        self.assertLess(len(s.trail), 2)

    def test_fast_car(self):
        faster = lambda t: {"A": (-150 + 15 * t, 0)}                                               # 54 km/h faster than you
        track = Track().drive(20).drive(9, faster)
        self.assertEqual(track.said, ["Fast car behind."])
        track = Track(bend=250).drive(20).drive(9, lambda t: {"A": (-150 + 15 * t, 3)})            # also through a long corner
        self.assertEqual(track.said[0], "Fast car behind, on your right.")
        track = Track().drive(20).drive(20, lambda t: {"A": (-60, 0)})                             # just following you
        self.assertEqual(track.said, [])
        track = Track().drive(5).drive(9, faster)                                                  # everyone's close after the start
        self.assertEqual([s for s in track.said if "Fast" in s], [])

    def test_braking_is_not_a_fast_car(self):
        """You go from 290 to 70 km/h. The one behind does the same thing at the same spot, a second later, so gets closer in metres."""
        speed = lambda t: 80.0 if t < 20 else max(20.0, 80 - 40 * (t - 20))
        way = lambda t: sum(speed(i / 100) for i in range(round(t * 100))) / 100
        track = Track(speed).drive(19.5)
        started = track.t - 100
        track.drive(5, lambda t: {"A": (way(started + t - 1.0) - way(started + t), 0)})
        self.assertEqual(track.said, [])

    def test_colours(self):
        """Only within a second: first green, then orange, and red when they're here. At 60 m/s."""
        track = Track().drive(20)
        for ahead, right, colour in ((-150, 0, ""), (-66, 0, ""), (-54, 0, "safe"), (-40, 0, "safe"), (-30, 0, "close"), (-20, 0, "close"),
                                     (-12, 0, "here"), (0, 3, "here"), (10, 0, "front"), (30, 0, "")):
            track.drive(1.0, lambda t: {"A": (ahead, right)})
            self.assertEqual(track.colours, {"A": colour} if colour else {}, ahead)
            self.assertEqual(track.spotter.tight, colour in ("close", "here"), ahead)
        track.drive(0.5, lambda t: {"A": (60, 0), "B": (-400, 0)})
        self.assertEqual(track.colours, {})
        slow = Track(lambda t: 8.0).drive(20).drive(0.5, lambda t: {"A": (-11, 0)})                  # close in metres, but more than a second
        self.assertEqual(slow.colours, {})
        track.drive(0.5, lambda t: {"A": (-54, 0), "B": (-42, 0)})
        self.assertEqual({c[0]: c[4] for c in track.spotter.cars}, {"A": "", "B": "0.7"})          # seconds only for the first one behind you
        self.assertTrue(all(-20.4 < c[2] < 14.4 for c in track.spotter.cars))                       # inside the picture
        self.assertEqual(track.drive(0.2, lambda t: {"A": (-10, 0)}, in_pit=True).spotter.cars, [])

    def test_flashback_and_games_without_cars(self):
        track = Track().drive(20).drive(1, lambda t: {"A": (0, 3)})
        track.t -= 8                                                                                # back in time
        track.drive(1)
        self.assertEqual(track.said, ["Car right."])
        self.assertIsNotNone(track.spotter.clock)
        self.assertEqual(track.spotter.update(Snapshot(**{**BASE, "near": None})), "")
        self.assertEqual(track.spotter.cars, [])

    def test_every_call_is_ready_and_translated(self):
        for lang in ORDER:
            for text in SHOUTS:
                self.assertNotEqual(translate(text, lang), text)

    def test_the_demo_race_shows_it_all(self):
        lap, said, spotter = make_lap(), [], Spotter()
        for i in range(8 * 160):
            t = i / 160
            ms = t % 1 * lap["t"][-1]
            near = {car: on_track(lap, ms, np.interp(t, when, ahead), np.interp(t, when, right)) for car, (when, ahead, right) in FIGHTS.items()}
            place, ahead = on_track(lap, ms, 0, 0), on_track(lap, ms, 0.05, 0)
            cars = around((*place, 0), (ahead[0] - place[0], ahead[1] - place[1]), [(car, *spot, 0) for car, spot in near.items()])
            said.append(spotter.update(Snapshot(**{**BASE, "clock": t * lap["t"][-1] / 1000, "speed": 200, "place": place, "near": cars, "in_pit": 5.95 < t < 6.05})))
        self.assertEqual([s for s in said if s and "Still" not in s], ["Car right.", "Clear.", "Fast car behind, on your left.", "Car left.", "Clear.", "Car right.", "Clear."])


class OvertakeTest(unittest.TestCase):
    def test_names(self):
        def fight(before, after, names, **more):
            engineer, heard = Engineer(CFG), []
            for second in range(12):
                position = before if second < 5 else after
                decoder = F1Decoder()
                for packet in packets(lap=3, position=position, fraction=0.3, names=names, gap_ahead_ms=2000, gap_behind_ms=3000, **more):
                    decoder.feed(packet)
                heard += [c.text for c in engineer.update(decoder.snapshot(), 100.0 + second)]
            return [h for h in heard if "P" + str(after) in h]
        people = ["ANN", "BO", "CEES", "ME", "DE VRIES", "EVA", "FLO"] + ["X"] * 13
        self.assertEqual(fight(5, 4, people), ["You're past De Vries. Good job, that's P4."])
        self.assertEqual(fight(4, 5, people), ["De Vries got past you. We've dropped to P5. Head down."])
        self.assertEqual(fight(5, 4, ["Player"] * 20), ["Good job, that's P4."])
        self.assertEqual(fight(5, 4, ()), ["Good job, that's P4."])                                 # DRIVER4 isn't a name
        self.assertEqual(fight(6, 4, people), ["Good job, that's P4."])                             # two at once
        for fmt in (2024, 2025, 2026):                                                              # online players
            tags = ["ANN", "BO", "CEES", "ME", "xX_F4stTurtle_Xx", "Player", "Player"] + ["Player"] * 13
            with self.subTest(fmt=fmt):
                self.assertEqual(fight(5, 4, tags, fmt=fmt), ["You're past Fast Turtle. Good job, that's P4."])
                self.assertEqual(fight(5, 4, ["Player"] * 20, fmt=fmt, numbers=range(10, 32)), ["You're past number 14. Good job, that's P4."])
                self.assertEqual(fight(4, 5, ["Player"] * 20, fmt=fmt, numbers=range(10, 32)), ["Number 14 got past you. We've dropped to P5. Head down."])
        self.assertEqual(translate("You're past number 14. Good job, that's P4.", "es"), "Has pasado al número 14. Buen trabajo, ya eres P4.")
        self.assertEqual(translate("Number 14 got past you.", "it"), "Il numero 14 ti ha passato.")
        self.assertEqual(translate("You're past De Vries. Good job, that's P4.", "es"), "Has pasado a De Vries. Buen trabajo, ya eres P4.")
        self.assertEqual(translate("De Vries got past you. We've dropped to P5. Head down.", "fr").split(".")[0], "De Vries t'a passé")


class ShoutTest(unittest.TestCase):
    """A short call has to come right away, also in the middle of a sentence."""

    def speaker(self, **change):
        self.heard, self.opened = [], 0
        test = self

        class Out:
            def __enter__(self):
                test.opened += 1
                return self

            def __exit__(self, *_):
                pass

            def write(self, audio):
                test.heard.append(round(float(np.abs(audio).max()), 1))
                time.sleep(len(audio) / voice.VOICE_RATE / 4)          # four times as fast as real

        def make(text, **_):                                          # long sentences are 0.5 loud, short calls 0.9
            return np.full(24000 * (1 if "Car" in text else 4), 0.9 if "Car" in text else 0.5, "float32") * (1 if "Car" in text else 1), voice.VOICE_RATE
        said = []
        with mock.patch.object(voice.Speaker, "_load", lambda self: None):
            speaker = voice.Speaker({**CFG["voice"], "radio": "off", **change}, said.append)
        speaker.said, speaker._open = said, Out
        speaker.shouts, speaker.kokoro = ["Car left."], mock.Mock(create=make)
        end = time.monotonic() + 5
        while not speaker.ready and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(len(speaker.ready), 1)
        return speaker

    def wait(self, test, seconds=5):
        end = time.monotonic() + seconds
        while not test() and time.monotonic() < end:
            time.sleep(0.005)
        return test()

    def test_when_nothing_is_said(self):
        speaker = self.speaker()
        speaker.shout("Car left.")
        self.assertTrue(self.wait(lambda: self.heard == [0.9]))
        self.assertEqual(speaker.said, [])                             # not on the radio list, so "say that again" still works

    def test_in_the_middle_of_a_sentence(self):
        speaker = self.speaker()
        speaker.say("A long story about the tyres")
        self.assertTrue(self.wait(lambda: len(self.heard) > 10))
        speaker.shout("Car left.")
        self.assertTrue(self.wait(lambda: 0.9 in self.heard))
        self.assertLess(self.heard.index(0.9), 25)                     # didn't wait for the end
        self.wait(lambda: len(self.heard) > 80)
        self.assertEqual(self.heard[-4], 0.5)                          # and the sentence goes on
        self.assertEqual(self.opened, 1)

    def test_too_late_or_while_you_talk(self):
        speaker = self.speaker()
        speaker.hold.set()
        speaker.shout("Car left.")
        time.sleep(0.2)
        speaker.hold.clear()
        speaker.due = time.monotonic() - 0.1, "Car left."
        speaker.queue.put((-1, 0, 0, None))
        time.sleep(0.2)
        self.assertEqual(self.heard, [])
        speaker.settings["volume"] = 0
        speaker.shout("Car left.")
        time.sleep(0.2)
        self.assertEqual(self.heard, [])

    def test_a_new_voice_gets_its_own(self):
        speaker = self.speaker()
        speaker.settings["name"] = "am_michael"
        self.assertTrue(self.wait(lambda: len(speaker.ready) == 2))


class RadarSettingsTest(unittest.TestCase):
    def test_settings(self):
        cfg = {}
        settings.use(cfg, CFG, {"radar": True, "radar_at": [10, 20], "radar_size": "large", "topics": {"spotter": False}})
        self.assertEqual((cfg["radar"], cfg["radar_at"], cfg["radar_size"], cfg["topics"]["spotter"], cfg["topics"]["laps"]), (True, [10, 20], "large", False, True))
        settings.use(cfg, CFG, {"radar_size": "huge"})
        self.assertEqual((cfg["radar"], cfg["radar_size"], cfg["topics"]["spotter"]), (False, "normal", True))


if __name__ == "__main__":
    unittest.main()
