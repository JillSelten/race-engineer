"""Drives the same imaginary race in every game, with fake data in that game's own format. Run: python -m unittest"""
import contextlib
import io
import json
import mmap
import re
import os
import socket
import struct
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

import games as G
from brain import local_answer
from engineer import Engineer
from language import ORDER, translate
from main import App
from review import Recorder
from sim import at_time, make_lap, packets
from telemetry import FORMATS, F1Decoder, F1Source, Snapshot

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))
LAPS = [make_lap(m) for m in ({1: (20, 40, 40)}, {4: (10, 20, 0)}, {}, {6: (8, 0, 30)}, {2: (6, 0, 0)})]
TOTAL, LENGTH = 5, 5000.0
# The way round is the same in every lap. Games that learn the track measure along it, which isn't quite even here.
ALONG = np.concatenate([[0], np.cumsum(np.hypot(np.diff(LAPS[0]["x"]), np.diff(LAPS[0]["y"])))])


def put(data, table, base=0, **values):
    for name, value in values.items():
        at, kind, form = table.fields[name]
        if kind in "su":
            value = (value.encode("utf-16-le" if kind == "u" else "utf-8"),)
        form.pack_into(data, base + at, *(value if isinstance(value, (tuple, list)) else (value,)))


def race(standing_start=True):
    """An imaginary race, 10 times a second: up a place in lap 2, a stop of three seconds between laps 3 and 4."""
    fuel, last, best = 40.0, 0, 0
    state = lambda **kw: SimpleNamespace(**{**dict(
        total=TOTAL, last=last, best=best, position=5, cars=16, fuel=fuel, pit=False, stops=0, finished=False, wear=0.0, ahead=1.6, behind=2.4), **kw})
    if standing_start:
        for _ in range(20):
            yield state(lap=1, now=0, fraction=0.985, **{k: 0.0 for k in ("speed", "throttle", "brake", "x", "y")})
    for lap, line in enumerate(LAPS, 1):
        late, stood = 0, 0
        ms = 0
        while ms < line["t"][-1]:
            car = at_time(line, ms)
            pit = (lap == 3 and car["fraction"] > 0.96) or (lap == 4 and car["fraction"] < 0.03)
            if lap == 4 and ms >= 1000 and stood < 30:      # in the box
                stood, late, car["speed"] = stood + 1, late + 100, 0.0
            else:
                ms += 100
            wear = 6.0 * (lap - 1 + car["fraction"]) if lap < 4 else 6.0 * (lap - 4 + car["fraction"])
            yield state(lap=lap, now=int(car["now_ms"]) + late, fraction=car["fraction"], speed=car["speed"], throttle=car["throttle"],
                        brake=car["brake"], x=car["x"], y=car["y"], position=5 if (lap, ms) < (2, 20000) else 4,
                        fuel=fuel - 2.5 * (lap - 1 + car["fraction"]), wear=wear, pit=pit, stops=int(lap > 3 and not pit))
        last = round(line["t"][-1]) + late
        best = min(best or last, last)
    for tick in range(60):
        yield state(lap=TOTAL + 1, now=100 * tick, fraction=0.001 * tick, position=4, finished=True, speed=150.0, throttle=0.2, brake=0.0,
                    x=LAPS[0]["x"][0], y=LAPS[0]["y"][0], fuel=fuel - 2.5 * TOTAL, wear=12.0, stops=1)


class Memory:
    """Shared memory with names no real game uses."""
    made = 0

    def __init__(self, size):
        Memory.made += 1
        self.name = f"Local\\race_engineer_test_{os.getpid()}_{Memory.made}"
        self.map, self.data = mmap.mmap(-1, size, tagname=self.name), bytearray(size)

    def show(self):
        self.map[:len(self.data)] = bytes(self.data)


class FakeRaceRoom:
    def __init__(self):
        self.source, self.memory = G.RaceRoom(), Memory(G.RaceRoom.size)
        self.source.page = self.memory.name
        put(self.memory.data, G.R3E, major=3, cars_at=2008, car_size=328, track="Zandvoort", layout="Grand Prix", length=LENGTH, session=2, iteration=1,
            format=1, laps=TOTAL, left=-1.0, window=-1, window_to=-1, model=4590, valid=1, drive_through=-1.0, stop_go=-1.0, tyre=3, engine=1.0,
            gearbox=1.0, aero=1.0, suspension=1.0, cars=16)
        for i in range(16):
            put(self.memory.data, G.R3E_CAR, 2012 + 328 * i, name=f"Driver {i + 1}", place=i + 1)

    def show(self, s):
        put(self.memory.data, G.R3E, position=s.position, completed=s.lap - 1, fraction=s.fraction, now=s.now / 1000, last=s.last / 1000 or -1.0,
            best=s.best / 1000 or -1.0, speed=s.speed / 3.6, throttle=s.throttle, brake=s.brake, place=(s.x, 2.0, s.y), fuel=s.fuel,
            wear=(1 - s.wear / 100,) * 4, temp0=(90.0,) * 3, temp1=(91.0,) * 3, temp2=(80.0,) * 3, temp3=(81.0,) * 3, in_pit=int(s.pit), stops=s.stops,
            finish=int(s.finished), ahead=s.ahead, behind=s.behind, sector=int(s.fraction * 3))
        self.memory.show()


class FakeRFactor:
    """The race data comes 5 times a second here, the car data every time."""
    def __init__(self):
        self.source, self.tick, self.clock = G.RFactor(), 0, 100.0
        self.race, self.cars = Memory(560 + 128 * 584), Memory(16 + 128 * 1888)
        self.source.scoring, self.source.telemetry = self.race.name, self.cars.name
        self.at = 12, 560, 16
        struct.pack_into("<i", self.cars.data, 12, 3)

    def show(self, s):
        info, cars, wheels = self.at
        self.tick, self.clock = self.tick + 1, self.clock + 0.1
        if self.tick % 2:
            put(self.race.data, G.RF_INFO, info, track="Sebring", session=10, now=self.clock, end=0.0, laps=TOTAL, length=LENGTH, cars=3, phase=5, live=1,
                rain=0.0, air=21.0, road=30.0)
            for i, (place, name, behind) in enumerate(((s.position - 1, "Ann Ahead", 9.9), (s.position, "Me", s.ahead), (s.position + 1, "Bo Behind", s.behind))):
                put(self.race.data, G.RF_OTHER, cars + 584 * i, name=name, place=place, behind=behind, mine=int(i == 1), best=80.0 + i)
            put(self.race.data, G.RF_CAR, cars + 584, id=7, vehicle="Test GT3 #12", laps=s.lap - 1, sector=(int(s.fraction * 3) + 1) % 3,
                finish=int(s.finished), dist=s.fraction * LENGTH, best=s.best / 1000 or -1.0, last=s.last / 1000 or -1.0, stops=s.stops,
                in_pits=int(s.pit), started=self.clock - s.now / 1000, counts=2)
        for i, car in enumerate((3, 5, 7)):
            struct.pack_into("<i", self.cars.data, wheels + 1888 * i, car)
        put(self.cars.data, G.RF_WHEELS, wheels + 2 * 1888, now=self.clock, place=(s.x, 2.0, s.y), velocity=(0.0, 0.0, -s.speed / 3.6),
            throttle=s.throttle, brake=s.brake, fuel=s.fuel, tyre="Medium", **{f"wear{i}": 1 - s.wear / 100 for i in range(4)},
            **{f"temp{i}": (363.15,) * 3 for i in range(4)})
        self.race.show()
        self.cars.show()


class FakeLeMans(FakeRFactor):
    def __init__(self):
        super().__init__()
        self.source = G.LeMans()
        self.race = self.cars = Memory(324_820)
        self.source.page = self.race.name
        self.at = 1632, 2192, 128_468
        self.race.data[128_464:128_467] = bytes([3, 2, 1])


class FakeAutomobilista:
    def __init__(self):
        self.source, self.memory, self.sequence = G.Automobilista(), Memory(20_000), 0
        self.source.page = self.memory.name
        put(self.memory.data, G.AMS2, game=2, session=5, race=2, me=2, cars=16, car="Test GT4", laps=TOTAL, track="Interlagos", layout="Interlagos_GP",
            length=LENGTH, left=-1.0, tank=100.0, temp=(90.0, 91.0, 80.0, 81.0), air=21.0, road=30.0, aero=0.0, engine=0.0)

    def show(self, s):
        self.sequence += 2
        put(self.memory.data, G.AMS2, sequence=self.sequence, race=3 if s.finished else 2, best=s.best / 1000 or -1.0, last=s.last / 1000 or -1.0,
            now=s.now / 1000, ahead=s.ahead, behind=s.behind, pit=int(s.pit), fuel=s.fuel / 100, speed=s.speed / 3.6, throttle=s.throttle, brake=s.brake,
            wear=(s.wear / 200,) * 4)
        for i, place in enumerate((s.position - 1, s.position + 1, s.position)):
            put(self.memory.data, G.AMS2_CAR, 28 + 100 * i, active=1, name=("Ann Ahead", "Bo Behind", "Me")[i], position=place)
        put(self.memory.data, G.AMS2_CAR, 28 + 200, place=(s.x, 2.0, s.y), dist=s.fraction * LENGTH, lap=s.lap, sector=int(s.fraction * 3))
        self.memory.show()


class FakeCompetizione:
    """Counts the lap a moment after the line, and gives the lap time even later."""
    def __init__(self):
        self.source, self.packet = G.Competizione(), 0
        prefix = f"Local\\race_engineer_test_{os.getpid()}_acc_"
        self.source.prefix, self.source.program = prefix, "python"
        self.pages = {}
        for name, table in (("graphics", G.ACC), ("physics", G.ACC_CAR), ("static", G.ACC_STATIC)):
            memory = Memory(4096)
            memory.map = mmap.mmap(-1, 4096, tagname=prefix + name)
            self.pages[name] = memory
        put(self.pages["static"].data, G.ACC_STATIC, car="amr_v8_vantage_gt3", track="mount_panorama")
        put(self.pages["graphics"].data, G.ACC, status=2, session=2, total=TOTAL, cars=16, ids=(9, 4, 6) + (0,) * 57, me=4, valid=1, left=-1.0,
            tyre="dry_compound")
        self.late = [(0, 0)] * 3

    def show(self, s):
        self.packet += 1
        self.late = [*self.late[1:], (s.lap - 1, s.last)]
        put(self.pages["graphics"].data, G.ACC, packet=self.packet, laps=self.late[1][0], position=s.position, now=s.now, last=self.late[0][1] or 2**31 - 1,
            best=s.best or 2**31 - 1, in_pit=int(s.pit), sector=int(s.fraction * 3), fraction=s.fraction,
            places=(1.0, 2.0, 3.0, s.x, 2.0, s.y) + (0.0,) * 174, flag=5 if s.finished else 0)
        put(self.pages["physics"].data, G.ACC_CAR, throttle=s.throttle, brake=s.brake, fuel=s.fuel, speed=s.speed, temp=(90.0, 91.0, 80.0, 81.0),
            air=21.0, road=30.0)
        for memory in self.pages.values():
            memory.show()


class FakeEvo:
    def __init__(self):
        self.source, self.packet = G.Evo(), 0
        prefix = f"Local\\race_engineer_test_{os.getpid()}_evo_"
        self.source.prefix = prefix
        self.pages = {}
        for name, size in (("graphics", 5000), ("physics", 1000), ("static", 1000)):
            memory = Memory(size)
            memory.map = mmap.mmap(-1, size, tagname=prefix + name)
            self.pages[name] = memory
        put(self.pages["static"].data, G.EVO_STATIC, session=1, track="Brands Hatch", layout="Indy", length=LENGTH)
        put(self.pages["graphics"].data, G.EVO, status=2, player=(77, 78), total=TOTAL, cars=16, car="ks_alfa_giulia", tyre="Semislick",
            ids=(11, 12, 77, 78) + (0,) * 116, temp0=90.0, temp1=91.0, temp2=80.0, temp3=81.0, left=-1)

    def show(self, s):
        self.packet += 1
        put(self.pages["graphics"].data, G.EVO, packet=self.packet, now=s.now, last=s.last, best=s.best, fuel=s.fuel, fraction=s.fraction, laps=s.lap - 1,
            position=s.position, pit=int(s.pit), places=(1.0, 2.0, 3.0, s.x, 2.0, s.y) + (0.0,) * 174, ahead=s.ahead, behind=s.behind,
            flag=8 if s.finished else 0)
        put(self.pages["physics"].data, G.ACC_CAR, throttle=s.throttle, brake=s.brake, speed=s.speed, air=21.0, road=30.0)
        for memory in self.pages.values():
            memory.show()


SESSION_TEXT = """---
WeekendInfo:
 TrackName: okayama full
 TrackLength: 5.00 km
 TrackDisplayName: Okayama International Circuit
 TrackConfigName: Full Course
SessionInfo:
 Sessions:
 - SessionNum: 0
   SessionLaps: unlimited
   SessionType: Practice
 - SessionNum: 1
   SessionLaps: 5
   SessionType: Race
DriverInfo:
 DriverCarIdx: 1
 Drivers:
 - CarIdx: 0
   UserName: Ann Ahead
   CarScreenName: Test MX-5
 - CarIdx: 1
   UserName: Me
   CarScreenName: Test MX-5
 - CarIdx: 2
   UserName: Bo Behind
   CarScreenName: Test MX-5
"""


class FakeIRacing:
    VALUES = {"IsOnTrack": "?", "IsReplayPlaying": "?", "SessionNum": "i", "SessionUniqueID": "i", "PlayerCarIdx": "i", "SessionFlags": "I", "SessionState": "i",
              "Lap": "i", "PlayerCarPosition": "i", "SessionTimeRemain": "d", "CarIdxPosition": "4i", "CarIdxF2Time": "4f", "LapDistPct": "f",
              "LapCurrentLapTime": "f", "LapLastLapTime": "f", "LapBestLapTime": "f", "Speed": "f", "Throttle": "f", "Brake": "f", "OnPitRoad": "?",
              "FuelLevel": "f", "AirTemp": "f", "TrackTempCrew": "f", "Precipitation": "f"}

    def __init__(self):
        self.source, self.memory, self.tick = G.IRacing(), Memory(16_000), 100
        self.source.page = self.memory.name
        data, at, self.where = self.memory.data, 0, {}
        text = SESSION_TEXT.encode()
        for i, (name, code) in enumerate(self.VALUES.items()):
            kind, many = {"?": 1, "i": 2, "I": 3, "f": 4, "d": 5}[code[-1]], int(code[:-1] or 1)
            size = struct.calcsize(code)
            struct.pack_into("<iii4s32s", data, 112 + 144 * i, kind, at, many, b"", name.encode())
            self.where[name], at = (at, code), at + size
        self.text_at, self.values_at = 8000, (10_000, 12_000, 14_000)
        data[8000:8000 + len(text)] = text
        struct.pack_into("<10i", data, 0, 2, 1, 60, 1, len(text), 8000, len(self.VALUES), 112, 3, at)

    def show(self, s):
        self.tick += 1
        data, turn = self.memory.data, self.tick % 3       # the game writes to three places in turn
        struct.pack_into("<ii", data, 48 + 16 * turn, self.tick, self.values_at[turn])
        places = (s.position - 1, s.position, s.position + 1, 0)
        for name, value in dict(
                IsOnTrack=True, IsReplayPlaying=False, SessionNum=1, SessionUniqueID=5, PlayerCarIdx=1, SessionFlags=0x4 if not s.finished else 0x1,
                SessionState=5 if s.lap > 4 and s.fraction > 0.95 or s.finished else 4, Lap=s.lap, PlayerCarPosition=s.position, SessionTimeRemain=604800.0, CarIdxPosition=places,
                CarIdxF2Time=(10.0, 10.0 + s.ahead, 10.0 + s.ahead + s.behind, 0.0), LapDistPct=s.fraction, LapCurrentLapTime=s.now / 1000,
                LapLastLapTime=s.last / 1000 or -1.0, LapBestLapTime=s.best / 1000, Speed=s.speed / 3.6, Throttle=s.throttle, Brake=s.brake,
                OnPitRoad=s.pit, FuelLevel=s.fuel, AirTemp=21.0, TrackTempCrew=30.0, Precipitation=0.0).items():
            at, code = self.where[name]
            struct.pack_into("<" + code, data, self.values_at[turn] + at, *(value if isinstance(value, tuple) else (value,)))
        self.memory.show()


class FakeForza:
    def __init__(self, size=331):
        self.source, self.size, self.clock = G.Forza(), size, 0.0

    def show(self, s):
        data, at = bytearray(self.size), G.Forza.SIZES[self.size][1]
        self.clock += 0.1
        put(data, G.FORZA, on=1, car=2468)
        put(data, G.FORZA_DASH, at, place=(s.x, 2.0, s.y), speed=s.speed / 3.6, temp=(194.0, 194.0, 176.0, 176.0), fuel=s.fuel / 100, last=s.last / 1000,
            now=s.now / 1000, race=self.clock, lap=s.lap - 1, position=s.position, throttle=round(255 * s.throttle), brake=round(255 * s.brake))
        if self.size == 331:
            struct.pack_into("<4fi", data, 311, *(s.wear / 100,) * 4, 110)
        self.source.feed(bytes(data))


class FakeDirt:
    def __init__(self):
        self.source = G.Dirt()

    def show(self, s):
        data = bytearray(264)
        put(data, G.DIRT, now=s.now / 1000, dist=s.fraction * LENGTH, x=s.x, y=s.y, speed=s.speed / 3.6, throttle=s.throttle, brake=s.brake,
            lap=float(s.lap - 1), position=float(s.position), laps=float(TOTAL), length=LENGTH, last=s.last / 1000)
        self.source.feed(bytes(data))


def gt7_packet(s, number):
    data = bytearray(296)
    data[:4] = b"0S7G"
    put(data, G.GT7, x=s.x, y=s.y, fuel=s.fuel, tank=100.0, speed=s.speed / 3.6, temp=(90.0, 90.0, 80.0, 80.0), id=number, lap=s.lap, laps=TOTAL,
        best=s.best or -1, last=s.last or -1, position=-1, cars=16, flags=1, throttle=round(255 * s.throttle), brake=round(255 * s.brake), car=1234)
    seed = 0x12345678 + number
    out = bytearray(G.salsa20(bytes(data), G.GT7_KEY, struct.pack("<II", seed ^ 0xDEADBEAF, seed)))
    struct.pack_into("<I", out, 0x40, seed)
    return bytes(out)


class FakeGranTurismo:
    def __init__(self):
        self.source, self.number = G.GranTurismo(), 0
        self.source._listen = lambda now: None              # the network has its own test

    def show(self, s):
        self.number += 6
        self.source.data, self.source.heard = G.gt7_open(gt7_packet(s, self.number)), G.time.monotonic()


FAKES = {"r3e": FakeRaceRoom, "rf2": FakeRFactor, "lmu": FakeLeMans, "ams2": FakeAutomobilista, "acc": FakeCompetizione, "evo": FakeEvo,
         "iracing": FakeIRacing, "forza": FakeForza, "dirt": FakeDirt, "gt7": FakeGranTurismo}
LEARNS = ("forza", "gt7")                                    # these need a lap to learn the track


class Drive:
    """The race in one game: what the app sees, says and saves."""
    everything = []

    def __init__(self, fake, states=None):
        self.heard, self.snaps, self.clock = [], [], 1000.0
        self.engineer, self.recorder = Engineer(CFG), Recorder()
        with mock.patch.object(G, "time", SimpleNamespace(monotonic=lambda: self.clock)):
            for state in states or race(standing_start=not isinstance(fake, (FakeForza, FakeGranTurismo))):
                self.clock += 0.1
                fake.show(state)
                snap = fake.source.poll()
                for point in fake.source.samples:
                    self.recorder.feed(point)
                fake.source.samples.clear()
                if snap:
                    self.snaps.append((state, snap))
                    self.heard += [c.text for c in self.engineer.update(snap, self.clock)]
        Drive.everything += self.heard

    def said(self, text):
        return sum(text in h for h in self.heard)


class RaceTest(unittest.TestCase):
    def test_the_same_race_in_every_game(self):
        for game, fake in FAKES.items():
            with self.subTest(game):
                d = Drive(fake())
                self.assertEqual(len(d.snaps), len(list(race(game not in LEARNS))))
                lacks = d.snaps[0][1].missing
                self.assertEqual(d.said("Radio check"), 1, d.heard)
                self.assertEqual(d.said("Race at"), int(game not in ("forza", "gt7", "dirt")), d.heard)
                if game != "forza":                                 # doesn't say how long the race is
                    self.assertEqual((d.said("2 laps to go."), d.said("Last lap. Bring it home."), d.said("Chequered flag.")), (1, 1, 1), d.heard)
                if game != "gt7":                                   # nor this one your place, once you're racing
                    self.assertEqual((d.said("Good job, that's P4."), d.said("dropped")), (1, 0), d.heard)
                self.assertEqual(d.said("to the car ahead"), 0 if "gaps" in lacks else 4, d.heard)
                if game not in LEARNS + ("dirt",):                  # those three don't say you're in the pits
                    self.assertEqual((d.said("You're out in P4."), d.said("The stop took")), (1, 1), d.heard)
                self.assertEqual((d.said("damage"), d.said("penalty"), d.said("raining"), d.said("Fuel is short"), d.said("Tyres")), (0,) * 5, d.heard)
                # The laps for the review, with the right times. Lap 1 starts on the grid, and two games learn the track in lap 2.
                laps = {lap["lap"]: lap for lap in d.recorder.session["laps"]}
                self.assertEqual(sorted(laps), [3, 4, 5] if game in LEARNS else [1, 2, 3, 4, 5])
                for number, lap in laps.items():
                    self.assertAlmostEqual(lap["ms"], round(LAPS[number - 1]["t"][-1]) + 3000 * (number == 4), delta=1)
                    half = np.interp(ALONG[-1] / 2, ALONG, LAPS[number - 1]["t"]) if game in LEARNS else LAPS[number - 1]["t"][250]
                    self.assertAlmostEqual(lap["t"][len(lap["t"]) // 2], half + 3000 * (number == 4), delta=130)
                self.assertAlmostEqual(d.recorder.session["length"], ALONG[-1] if game in LEARNS else LENGTH, delta=60)
                self.assertEqual(len(d.recorder.session["map"]) > 0, game != "iracing")

    def test_the_numbers(self):
        for game, fake in FAKES.items():
            with self.subTest(game):
                states = [s for s in race(game not in LEARNS) if s.lap < 4]
                d = Drive(fake(), states)
                s, snap = d.snaps[-300]
                self.assertEqual((snap.lap, snap.session, snap.last_lap_ms, snap.finished, snap.in_pit), (3, "race", s.last, False, False))
                around = np.interp(s.fraction, LAPS[0]["grid"], ALONG) / ALONG[-1] if game in LEARNS else s.fraction
                self.assertAlmostEqual(snap.lap_fraction, around, delta=0.003)
                if game != "gt7":
                    self.assertEqual(snap.position, 4)
                if "fuel" not in snap.missing:
                    self.assertAlmostEqual(snap.fuel, s.fuel, delta=0.01)
                if "wear" not in snap.missing:
                    self.assertAlmostEqual(max(snap.wear), s.wear, delta=0.01)
                if game not in ("dirt", "iracing"):         # iRacing only measures them in the pits
                    self.assertAlmostEqual(max(snap.tyre_temp), 90.5, delta=0.6)
                if "gaps" not in snap.missing:
                    self.assertAlmostEqual(snap.gap_ahead_s, s.ahead, delta=0.001)
                    self.assertAlmostEqual(snap.gap_behind_s, s.behind, delta=0.001)
                self.assertEqual(snap.damage, {})

    def test_names(self):
        first = lambda fake: Drive(fake, [s for s in race() if s.lap == 1][:200]).snaps[-1][1]
        s = first(FakeRaceRoom())
        self.assertEqual((s.game, s.track, s.car, s.tyre), ("RaceRoom", "Zandvoort Grand Prix", "car 4590", "medium"))
        self.assertEqual((s.car_ahead, s.car_behind), ({"name": "Driver 4", "position": 4}, {"name": "Driver 6", "position": 6}))
        s = first(FakeLeMans())
        self.assertEqual((s.game, s.track, s.car, s.tyre, s.weather), ("Le Mans Ultimate", "Sebring", "Test GT3 #12", "Medium", "dry"))
        self.assertEqual((s.car_ahead["name"], s.car_behind["name"], s.track_temp), ("Ann Ahead", "Bo Behind", 30))
        s = first(FakeAutomobilista())
        self.assertEqual((s.game, s.track, s.car, s.car_ahead["name"]), ("Automobilista 2", "Interlagos GP", "Test GT4", "Ann Ahead"))
        s = first(FakeCompetizione())
        self.assertEqual((s.game, s.track, s.car, s.tyre), ("Assetto Corsa Competizione", "Mount Panorama", "amr v8 vantage gt3", "dry tyres"))
        s = first(FakeEvo())
        self.assertEqual((s.game, s.track, s.car, s.tyre), ("Assetto Corsa EVO", "Brands Hatch Indy", "ks alfa giulia", "Semislick"))
        s = first(FakeIRacing())
        self.assertEqual((s.track, s.car, s.total_laps, s.cars), ("Okayama International Circuit Full Course", "Test MX-5", 5, 3))
        self.assertEqual((s.car_ahead["name"], s.car_behind["name"]), ("Ann Ahead", "Bo Behind"))
        for size, name, missing in ((311, "Forza Motorsport", True), (331, "Forza Motorsport", False), (324, "Forza Horizon", True)):
            s = first(FakeForza(size))
            self.assertEqual((s.game, "wear" in s.missing, s.fuel_unit), (name, missing, "percent"))


class DetailTest(unittest.TestCase):
    def test_menus_and_other_versions(self):
        fake, state = FakeRaceRoom(), next(s for s in race() if s.lap == 2)
        self.assertIsNone(fake.source.poll())               # the game isn't running yet
        fake.show(state)
        self.assertIsNotNone(fake.source.poll())
        for change in ({"paused": 1}, {"menus": 1}, {"replay": 1}, {"session": -1}, {"control": 3}):
            before = bytes(fake.memory.data)
            put(fake.memory.data, G.R3E, **change)
            fake.memory.show()
            self.assertIsNone(fake.source.poll(), change)
            fake.memory.data[:] = before
        put(fake.memory.data, G.R3E, car_size=336)
        fake.memory.show()
        self.assertIsNone(fake.source.poll())
        self.assertIn("RaceRoom update", fake.source.problem)

        for fake, change in ((FakeAutomobilista(), {"game": 1}), (FakeAutomobilista(), {"game": 3})):
            put(fake.memory.data, G.AMS2, **change)
            fake.show(state)
            self.assertIsNone(fake.source.poll())
        fake = FakeAutomobilista()                          # a page that's being written the whole time
        fake.sequence = 1
        fake.show(state)
        self.assertIsNone(fake.source.poll())
        fake = FakeRFactor()
        fake.show(state)
        fake.race.map[0] = 1                                # the plugin is halfway
        self.assertIsNone(fake.source.poll())
        fake = FakeCompetizione()
        fake.show(state)
        self.assertIsNotNone(fake.source.poll())
        fake.source.program = "no such program"             # then this is the first Assetto Corsa
        with mock.patch.dict(G._programs, at=-1e9):
            self.assertIsNone(fake.source.poll())

    def test_a_game_that_stopped(self):
        fake, clock = FakeEvo(), SimpleNamespace(now=5.0)
        with mock.patch.object(G, "time", SimpleNamespace(monotonic=lambda: clock.now)):
            fake.show(next(s for s in race() if s.lap == 2))
            self.assertIsNotNone(fake.source.poll())
            clock.now += 1.5
            self.assertIsNotNone(fake.source.poll())
            clock.now += 1
            self.assertIsNone(fake.source.poll())
        fake = FakeForza()
        self.assertIsNone(fake.source.poll())

    def test_raceroom_window_flags_and_penalties(self):
        fake = FakeRaceRoom()
        put(fake.memory.data, G.R3E, window=1, window_to=3)
        states = []
        for s in race():
            if s.lap < 4:
                states.append(s)

        def show(s, plain=fake.show):
            put(fake.memory.data, G.R3E, window=2 if s.lap >= 2 else 1, yellow=int(s.lap == 1 and 0.3 < s.fraction < 0.5),
                drive_through=0.0 if s.lap == 2 and s.fraction > 0.5 else -1.0, aero=0.8 if s.lap == 2 else 1.0)
            plain(s)
        fake.show = show
        d = Drive(fake, states)
        for text in ("Yellow flag, be careful.", "Green flag.", "The pit window is open.", "You have a drive-through penalty.", "We have aero damage.",
                     "Last lap of the pit window. Box this lap, box, box.", "Box, box."):
            self.assertGreaterEqual(d.said(text), 1, (text, d.heard))
        self.assertEqual(d.said("The pit window is open."), 1)
        snap = next(snap for s, snap in d.snaps if s.lap == 2 and s.fraction > 0.1)
        self.assertEqual(local_answer("when is the pit window", snap, {}, {}), "The pit window is open. You can stop until lap 3.")

    def test_time_and_one_more_lap(self):
        fake = FakeRaceRoom()
        whole = sum(lap["t"][-1] for lap in LAPS[:3]) / 1000 + 20       # runs out early in lap 4, so lap 5 is the last one
        put(fake.memory.data, G.R3E, format=2, laps=-1)
        clock = SimpleNamespace(left=whole)

        def show(s, plain=fake.show):
            clock.left = max(0.0, clock.left - 0.1 * (s.speed > 0))
            put(fake.memory.data, G.R3E, left=clock.left)
            plain(s)
        fake.show = show
        d = Drive(fake)
        self.assertEqual((d.said("2 laps to go."), d.said("Last lap. Bring it home.")), (1, 1), d.heard)
        last = next(i for i, h in enumerate(d.heard) if "Last lap" in h)
        self.assertGreater(last, next(i for i, h in enumerate(d.heard) if "2 laps to go" in h))
        self.assertTrue(any(snap.lap == 5 and snap.time_left_s == 0 for _, snap in d.snaps))

    def test_qualifying(self):
        """Out of the pits, a lap, a lap that doesn't count."""
        def states():
            for lap, line in enumerate(LAPS[:3], 1):
                for ms in range(0, int(line["t"][-1]), 100):
                    car = at_time(line, ms)
                    yield SimpleNamespace(
                        lap=lap, now=ms, fraction=car["fraction"], speed=car["speed"], throttle=car["throttle"], brake=car["brake"], x=car["x"], y=car["y"],
                        last=round(LAPS[lap - 2]["t"][-1]) if lap > 1 else 0, best=round(LAPS[1]["t"][-1]) if lap > 2 else 0, position=3, cars=16,
                        pit=lap == 1 and car["fraction"] < 0.05, stops=0, finished=False, fuel=20 - lap, wear=1.0, ahead=1.0, behind=1.0)
            line = LAPS[3]
            for ms in range(0, 10000, 100):
                car = at_time(line, ms)
                yield SimpleNamespace(**{**{k: car[k] for k in ("fraction", "speed", "throttle", "brake", "x", "y")}, **dict(
                    lap=4, now=ms, last=round(LAPS[2]["t"][-1]), best=round(LAPS[1]["t"][-1]), position=3, cars=16, pit=False, stops=0, finished=False,
                    fuel=16, wear=1.0, ahead=1.0, behind=1.0)})
        fake = FakeRaceRoom()
        put(fake.memory.data, G.R3E, session=1, format=0, left=600.0, leader_best=70.0)

        def show(s, plain=fake.show):
            put(fake.memory.data, G.R3E, valid=0 if s.lap == 3 and s.fraction > 0.4 else 1)
            plain(s)
        fake.show = show
        d = Drive(fake, list(states()))
        self.assertEqual((d.said("Flying lap coming up"), d.said("Track limits."), d.said("that lap doesn't count"), d.said("off P1")), (1, 1, 1, 1), d.heard)
        self.assertEqual({snap.lap_type for s, snap in d.snaps if s.lap == 1 and not s.pit}, {"out lap"})
        self.assertEqual([(lap["lap"], lap["note"]) for lap in d.recorder.session["laps"]][-2:], [(2, ""), (3, "not valid")])

    def test_safety_car_and_penalty_in_lmu(self):
        fake = FakeLeMans()

        def show(s, plain=fake.show):
            plain(s)
            info, cars, _ = fake.at
            put(fake.race.data, G.RF_INFO, info, phase=6 if s.lap == 2 else 5, rain=0.2 if s.lap == 3 else 0.0)
            put(fake.race.data, G.RF_CAR, cars + 584, flag=6 if s.lap == 1 and s.fraction > 0.5 else 0, penalties=int(s.lap == 3 and s.fraction > 0.5))
            fake.race.show()
        fake.show = show
        d = Drive(fake, [s for s in race() if s.lap < 4])
        for text in ("Safety car, safety car.", "Green flag, green flag. The race is on.", "Blue flag", "We have a penalty.", "It's raining."):
            self.assertEqual(d.said(text), 1, (text, d.heard))

    def test_forza_rewind_restart_and_free_roam(self):
        fake, states = FakeForza(324), [s for s in race(False) if s.lap < 3]
        d = Drive(fake, states)
        self.assertEqual(d.said("Radio check"), 1)
        fake.clock = 0.0                                    # a new race
        d.heard.clear()
        with mock.patch.object(G, "time", SimpleNamespace(monotonic=lambda: 1.0)):
            fake.show(states[10])
            self.assertEqual(d.engineer.update(fake.source.poll(), 99999.0)[0].text, "Radio check. I'm with you.")
            states[10].position = 0                         # just driving around
            fake.show(states[10])
            self.assertIsNone(fake.source.poll())

    def test_gran_turismo_over_the_network(self):
        console = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        console.bind(("127.0.0.1", 0))
        console.settimeout(2)
        source = G.GranTurismo()
        source.host, source.port, source.console, source.ask_port = "127.0.0.1", 0, "127.0.0.1", console.getsockname()[1]
        self.assertIsNone(source.poll())
        asked, where = console.recvfrom(16)
        self.assertEqual(asked, b"A")
        state = next(s for s in race(False) if s.lap == 2)
        console.sendto(b"nonsense", where)
        console.sendto(bytes(296), where)
        console.sendto(gt7_packet(state, 60), where)
        for _ in range(100):
            if snap := source.poll():
                break
            G.time.sleep(0.01)
        self.assertEqual((snap.game, snap.lap, snap.total_laps, snap.track), ("Gran Turismo 7", 2, 5, ""))
        self.assertAlmostEqual(snap.fuel, state.fuel, places=3)
        source.stop()
        self.assertIsNone(source.sock)
        busy = G.GranTurismo()                              # another program has the port
        busy.host, busy.port = "127.0.0.1", console.getsockname()[1]
        self.assertIsNone(busy.poll())
        self.assertIn("Another program is using port", busy.problem)
        busy.stop()
        self.assertIsNone(busy.problem)
        console.close()


class ChoiceTest(unittest.TestCase):
    """Which game the app listens to."""
    def test_choice(self):
        asked = []

        def game(name, live=False):
            snap = SimpleNamespace(game=name) if live else None
            return SimpleNamespace(id=name, samples=[], problem=None, stop=lambda: None, poll=lambda: asked.append(name) or snap)
        ids = ["acc", "evo", "r3e", "gt7", "ac"]

        def poll(choice, live=(), driver="me"):
            asked.clear()
            app = SimpleNamespace(cfg={"game": choice}, demo_stop=None, driver=driver, f1=None, sources=[game(i, i in live) for i in ids])
            snap = App.poll(app)[0]
            return snap and snap.game, list(asked)
        self.assertEqual(poll("auto"), (None, ["acc", "evo", "r3e", "ac"]))
        self.assertEqual(poll("auto", ["evo", "ac"]), ("evo", ["acc", "evo"]))
        self.assertEqual(poll("gt7", ["gt7", "ac"]), ("gt7", ["gt7"]))
        self.assertEqual(poll("ac", ["ac"]), ("ac", ["acc", "ac"]))
        self.assertEqual(poll("acc", ["acc"]), ("acc", ["acc"]))
        self.assertEqual(poll("f1"), (None, []))
        self.assertEqual(poll("auto", ["ac"], driver=None), (None, []))

    def test_every_game_can_be_chosen(self):
        self.assertEqual({s.id for s in G.sources()} | {"auto", "f1", "ac"}, set(G.GAMES))

    def test_games_on_the_f1_port(self):
        guests = [s for s in G.sources() if hasattr(s, "takes")]
        f1 = {size for lay in FORMATS.values() for size in lay["sizes"].values()}
        for size in range(1500):
            takers = [g.id for g in guests if g.takes(bytes(size))]
            self.assertLessEqual(len(takers), 1)
            self.assertFalse(takers and size in f1, size)


class AnswerTest(unittest.TestCase):
    def test_what_a_game_does_not_share(self):
        s = Snapshot("iRacing", 1, "race", "Okayama", lap=3, position=0, tyre_temp=(80, 85, 0, 0), weather="dry",
                     missing=("wear", "gaps", "damage", "forecast", "fuel"))
        answers = {q: local_answer(q, s, {}, {}) for q in ("gap", "fuel", "tyres", "damage", "weather", "position", "setup")}
        self.assertEqual(answers, {
            "gap": "iRacing doesn't give me gaps.", "fuel": "iRacing doesn't tell me how much fuel you have.",
            "tyres": "iRacing doesn't tell me how worn the tyres are. The hottest tyre is 85 degrees.",
            "damage": "iRacing doesn't tell me about damage.", "weather": "It's dry right now. iRacing doesn't give me a forecast.",
            "position": "I don't know your position here.", "setup": "I can only work on setups in F1 24 and F1 25."})
        forza = Snapshot("Forza Motorsport", 1, "race", lap=3, position=3, fuel=40.0, fuel_unit="percent", pit_open=True, pit_closes=7)
        texts = [*answers.values(), *(local_answer(q, forza, {}, {}) for q in ("fuel", "position", "pit window", "change to soft tyres"))]
        texts += ["We have aero damage.", "We have suspension damage and gearbox damage.", "The pit window is open.", "1.2 off P1.",
                  "That was a 1:19.5. You're P3. 1.2 off P1."]
        for lang in ORDER:
            missed = io.StringIO()
            with contextlib.redirect_stdout(missed):
                said = [translate(t, lang) for t in texts]
            self.assertEqual(missed.getvalue(), "")
            self.assertEqual([t for t in said if re.search(r"\b(the|you|your|percent|damage|doesn't|laps?|dry|window|off)\b", t)] if lang != "en" else [], [])


# ---------------------------------------------------------------- F1 2020 to F1 23, written down from the published formats

def old_packets(fmt, uid=9, t=0.0, lap=2, fraction=0.5, last_ms=81234, now_ms=40500, position=5, fuel=21.5, wear=12, pit=0, stops=1, kind=None,
                gap_metres=100, damage=0, window=(0, 0, 0), rain_in=None, warnings=0, status=1, paused=0):
    player, cars = 3, 22
    if fmt == 2023:
        head = lambda i: struct.pack("<HBBBBBQfIIBB", fmt, 23, 1, 0, 1, i, uid, t, 0, 0, player, 255)
    else:
        head = lambda i: struct.pack("<HBBBBQfIBB", fmt, 1, 0, 1, i, uid, t, 0, player, 255)
    kind = kind if kind is not None else 10
    session = struct.pack("<BbbBHBbBHHBBBBBB", 0, 30, 22, 8, 5000, kind, 11, 0, 1800, 7200, 80, paused, 0, 255, 0, 21) + bytes(21 * 5) + bytes([0, 1])
    samples = [(kind, rain_in, 3)] if rain_in is not None else []
    session += bytes([len(samples)])
    if fmt == 2020:
        session += b"".join(struct.pack("<BBBbb", *s, 25, 20) for s in samples).ljust(20 * 5, b"\0")
    else:
        session += b"".join(struct.pack("<BBBbbbbB", *s, 25, 0, 20, 0, 80) for s in samples).ljust(56 * 8, b"\0")
        session += bytes(14) + bytes(window) + bytes({2021: 9, 2022: 16, 2023: 23}[fmt])
    laps = state = people = telem = hurt = b""
    order = [2, 0, 1, player, 4] if position == 4 else [2, 0, 1, 4, player]
    order += [c for c in range(cars) if c not in order][:15]
    for car in range(cars):
        place = order.index(car) + 1 if car in order else 0
        mine, dist = car == player, 5000 * (lap - 1 + fraction) + gap_metres * (position - place)
        last, now = (last_ms, now_ms) if mine else (81000, 40000)
        in_pit, stopped, driver, result = pit * mine, stops * mine, status if mine else 1, 2 if place else 0
        if fmt == 2020:
            laps += struct.pack("<ffHHfB3HHBHBHBfff9B", last / 1000, now / 1000, 0, 0, 80.5, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                dist % 5000, dist, 0.0, place, lap, in_pit, 1, 0, 0, place, driver, result)
            state += struct.pack("<5B3f2H2BH4BBBB4B3B3Bb", 0, 0, 1, 55, 0, fuel, 110.0, 0.0, 13000, 4000, 8, 0, 0, *(wear - 2, wear - 2, wear, wear - 1),
                                 18, 17, 4, 0, 0, 0, 0, damage * mine, 0, 0, 0, 0, 0, 0) + struct.pack("<fBfff", 2_000_000.0, 1, 0, 0, 0)
            people += struct.pack("<5B48sB", 0, 1, 2, 3, 4, f"OLD{car}".encode(), 1)
            telem += struct.pack("<HfffBbHBB4H4B4BH4f4B", 250 if mine else 200, 0.8, 0.0, 0.1, 0, 7, 11000, 0, 50, *(300,) * 4, *(80,) * 4, 90, 90, 95, 95,
                                 100, *(23.0,) * 4, *(0,) * 4)
        else:
            if fmt == 2023:
                laps += struct.pack("<IIHBHBHHfff", last, now, 0, 0, 0, 0, 0, 0, dist % 5000, dist, 0.0)
                laps += bytes([place, lap, in_pit, stopped, 1, 0, 0, warnings, warnings, 0, 0, place, driver, result, 0])
            else:
                laps += struct.pack("<IIHHfff", last, now, 0, 0, dist % 5000, dist, 0.0)
                laps += bytes([place, lap, in_pit, stopped, 1, 0, 0, warnings, 0, 0, place, driver, result, 0])
            laps += struct.pack("<HHB", 0, 0, 0)
            state += struct.pack("<5B3f2H2BH3Bb", 0, 0, 1, 55, 0, fuel, 110.0, 0.0, 13000, 4000, 8, 0, 0, 18, 17, 4, 0)
            state += (bytes(8) if fmt == 2023 else b"") + struct.pack("<fB3fB", 2_000_000.0, 1, 0, 0, 0, 0)
            hurt += struct.pack("<4f", wear - 2, wear - 2, wear, wear - 1) + bytes(8) + bytes([damage * mine]) + bytes(39 - 25 if fmt == 2021 else 42 - 25)
            people += struct.pack("<7B48s", 0, 1, 2, 3, 4, 5, 6, f"OLD{car}".encode()) + bytes(1 if fmt < 2023 else 3)
            telem += struct.pack("<HfffBbHBBH4H4B4BH4f4B", 250 if mine else 200, 0.8, 0.0, 0.1, 0, 7, 11000, 0, 50, 0, *(300,) * 4, *(80,) * 4, 90, 90, 95, 95,
                                 100, *(23.0,) * 4, *(0,) * 4)
    motion = bytearray(cars * 60)
    struct.pack_into("<3f", motion, player * 60, 12.0, 0.0, 34.0)
    sizes = FORMATS[fmt]["sizes"]
    motion = bytes(motion).ljust(sizes[0] - len(head(0)), b"\0")
    parts = {0: motion, 1: session, 2: laps, 4: bytes([20]) + people, 7: state, 6: telem}
    out = [head(i) + parts[i] for i in (0, 1, 2, 4, 7)]
    if fmt > 2020:
        out.append(head(10) + hurt)
    telem_packet = head(6) + telem
    out.append(telem_packet.ljust(sizes[6], b"\0"))
    if len(out[2]) < sizes[2]:                              # who you race against in time trial, at the end from F1 22 on
        out[2] = out[2].ljust(sizes[2], b"\0")
    return out


class ConsoleTest(unittest.TestCase):
    def test_hears_the_network_only_when_asked(self):
        f1 = F1Source(port=0)
        self.addCleanup(lambda: f1.sock.close())
        port = f1.sock.getsockname()[1]
        for host in ("127.0.0.1", "0.0.0.0", "127.0.0.1"):
            f1.listen(host)
            self.assertEqual(f1.sock.getsockname(), (host, port))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as console:
                for p in packets(uid=5):
                    console.sendto(p, ("127.0.0.1", port))
            time.sleep(0.05)
            self.assertEqual(f1.poll().position, 5)


class OldF1Test(unittest.TestCase):
    def test_every_year(self):
        for fmt in (2020, 2021, 2022, 2023):
            with self.subTest(fmt):
                d = F1Decoder()
                packets = old_packets(fmt, damage=30, window=(4, 6, 9), rain_in=5, warnings=2)
                self.assertEqual({p[5 if fmt < 2023 else 6]: len(p) for p in packets},
                                 {i: size for i, size in FORMATS[fmt]["sizes"].items() if i not in (3, 11)})
                for p in packets:
                    d.feed(p)
                self.assertIsNone(d.problem)
                s = d.snapshot()
                self.assertEqual((s.game, s.session, s.track, s.lap, s.total_laps, s.position, s.cars), ("F1", "race", "Monza", 2, 8, 5, 20))
                self.assertEqual((s.fuel, s.wear, s.tyre_temp, s.tyre, s.tyre_age), (21.5, (12, 11, 10, 10), (95, 95, 90, 90), "medium", 4))
                self.assertEqual((s.last_lap_ms, s.lap_fraction, s.in_pit, s.car), (81234, 0.5, False, f"F1 {fmt}"))
                self.assertEqual((s.damage, s.ers_percent, s.track_temp, s.rain_in_min), ({"front left wing": 30}, 50, 30, 5))
                self.assertEqual((s.pit_stops, s.warnings, s.pit_window), (0, 0, None) if fmt == 2020 else (1, 2, (4, 6)))
                self.assertEqual((s.car_ahead["name"], s.car_ahead["position"]), ("OLD4", 4))
                point = d.samples[-1]
                self.assertEqual((point.speed, point.lap_ms, point.x, point.y, point.usable), (250, 40500, 12, 34, True))
                self.assertFalse(hasattr(point, "setup"))
                for p in old_packets(fmt, paused=1):
                    d.feed(p)
                self.assertIsNone(d.snapshot())

    def test_gaps_and_sessions(self):
        for fmt in (2020, 2021, 2022, 2023):
            with self.subTest(fmt):
                d = F1Decoder()
                for i in range(100):                        # 50 m/s, 100 metres apart is two seconds
                    for p in old_packets(fmt, t=i / 10, fraction=0.2 + i * 0.001):
                        d.feed(p)
                s = d.snapshot()
                self.assertAlmostEqual(s.gap_ahead_s, 2.0, delta=0.11)
                self.assertAlmostEqual(s.gap_behind_s, 2.0, delta=0.11)
                trial = 12 if fmt == 2020 else 13
                for kind, name in ((1, "practice"), (5, "qualifying"), (9, "qualifying"), (10, "race"), (11, "race"), (trial, "time trial")):
                    for p in old_packets(fmt, uid=kind, kind=kind):
                        d.feed(p)
                    self.assertEqual(d.snapshot().session, name)

    def test_the_engineer_understands(self):
        for fmt in (2020, 2022):
            d, e, heard = F1Decoder(), Engineer(CFG), []
            for i in range(60):
                for p in old_packets(fmt, t=float(i), lap=6 + i // 25, fraction=(i % 25) / 25, fuel=20 - i / 10, position=5 if i < 30 else 4):
                    d.feed(p)
                heard += [c.text for c in e.update(d.snapshot(), float(i))]
            self.assertEqual(sum("Radio check" in h for h in heard), 1)
            self.assertTrue({"2 laps to go.", "Last lap. Bring it home."} <= set(heard), heard)


if __name__ == "__main__":
    unittest.main()
