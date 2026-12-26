"""Reads live telemetry from F1 2020 to F1 25 (UDP) and Assetto Corsa (shared memory). The other games are in games.py.

Every source produces the same Snapshot, so the engineer doesn't care which game is running.
Wheel order everywhere in a Snapshot: front-left, front-right, rear-left, rear-right.
"""
import ctypes
import math
import socket
import struct
import time
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np


@dataclass
class Snapshot:
    game: str
    session_id: object
    session: str                      # practice / qualifying / race / time trial / other
    track: str = ""
    lap: int = 0
    total_laps: int = 0               # 0 = no lap limit
    time_left_s: float = 0.0
    lap_fraction: float = 0.0         # 0..1 around the lap
    position: int = 0
    cars: int = 0
    last_lap_ms: int = 0
    lap_invalid: bool = False
    fuel: float = 0.0                 # kg in F1, litres in Assetto Corsa
    fuel_unit: str = "kilos"
    wear: tuple = (0, 0, 0, 0)        # percent worn
    tyre_temp: tuple = (0, 0, 0, 0)
    tyre: str = ""
    tyre_age: int = 0
    in_pit: bool = False
    pit_stops: int = 0
    flag: str = ""                    # yellow / blue / black / penalty / chequered, and green in F1
    safety_car: str = ""              # safety car / virtual safety car
    finished: bool = False
    penalties_s: int = 0
    warnings: int = 0
    damage: dict = field(default_factory=dict)
    gap_ahead_s: float | None = None
    gap_behind_s: float | None = None
    car_ahead: dict | None = None
    car_behind: dict | None = None
    weather: str = ""
    rain_in_min: int | None = None    # minutes until forecast rain, None = none forecast
    track_temp: float = 0.0
    air_temp: float = 0.0
    ers_percent: int | None = None
    pit_window: tuple | None = None   # the game's own (ideal lap, latest lap)
    pit_rejoin: int = 0               # the place the game expects you to come out in, 0 = unknown
    pit_stop_ms: int = 0              # how long you stood still, while you're in the pits
    to_serve: str = ""                # drive-through / stop-go, until you've served it
    overtake_ready: bool = False
    drs: bool = False                 # you have DRS, or get it in a moment (F1)
    # Practice, qualifying and time trial. Times are 0 while unknown.
    lap_type: str = ""                # out lap / in lap, empty for a normal lap
    best_ms: int = 0                  # your best lap this session
    record_ms: int = 0                # your personal best at this track (F1 time trial)
    rival_ms: int = 0                 # the rival you picked (F1 time trial)
    fastest_ms: int = 0               # the quickest lap of anyone (F1)
    next_ms: int = 0                  # the best lap of whoever is one place ahead (F1)
    last_safe: int = 0                # last place that gets through this part of qualifying (F1)
    car: str = ""                     # keeps records apart, empty for F1 24 and up: those cars are close enough to share one
    news: tuple = ()                  # what race control said since the last snapshot (F1)
    missing: tuple = ()               # what this game doesn't share: wear / gaps / damage / forecast / fuel / radar
    pit_open: bool = False            # you may make your stop now, in games with a fixed pit window
    pit_closes: int = 0               # the last lap of that window, 0 = unknown
    extra_lap: bool = False           # one more lap after the clock has run out
    # For the radar and the spotter.
    clock: float = 0.0                # seconds, only goes back in a flashback or a new session
    speed: float = 0.0                # km/h
    place: tuple | None = None        # (x, y) on the map, like Point
    near: tuple | None = None         # the cars around you, None if the game doesn't share them


SIGHT = 450                           # metres; further than this never matters


class Near(NamedTuple):
    """A car close to yours."""
    who: object
    right: float                      # metres to your right, less than nothing is left
    ahead: float                      # metres in front of you, less than nothing is behind
    x: float
    y: float


def around(place, nose, others):
    """Turns places on the map into what you'd see from your car. The map is seen from above: x to the right, y down.

    place: (x, y, height) of your car. nose: (x, y) of the way it points. others: [(who, x, y, height)]."""
    size = math.hypot(*nose)
    if not size:
        return ()
    fx, fy = nose[0] / size, nose[1] / size
    out = []
    for who, x, y, up in others:
        dx, dy = x - place[0], y - place[1]
        if abs(up - place[2]) < 5 and math.hypot(dx, dy) < SIGHT:       # not the ones on a bridge
            out.append(Near(who, dy * fx - dx * fy, dx * fx + dy * fy, x, y))
    return tuple(out)


@dataclass
class Point:
    """One moment of a lap, for comparing laps. Every game sends these."""
    game: str
    uid: object
    t: float
    lap: int
    fraction: float
    lap_ms: int
    last_lap_ms: int
    note: str                         # why this isn't normal running: pit stop / out lap / in lap / not valid / safety car
    track: str
    length: float                     # metres
    session: str
    position: int
    tyre: str
    speed: float                      # km/h
    throttle: float
    brake: float
    x: float | None                   # place on the map, in metres
    y: float | None                   # seen from above, so down the screen
    sector: int                       # 0, 1, 2

    @property
    def usable(self):
        return self.note in ("", "out lap", "in lap")       # those two are ruled out by their pit stop and lap time


@dataclass
class DriveSample(Point):
    """Adds what is needed to work out driving style (F1 24 and up)."""
    steer: float                      # 0..1, either direction
    front_slip: float                 # average slip angle in degrees, either direction
    rear_slip: float
    front_ratio: float                # worst wheel slip ratio, spinning or locking
    rear_ratio: float
    setup: dict | None


# ---------------------------------------------------------------- F1

HEADER = struct.Struct("<HBBBBBQfIIBB")
OLD_HEADER = struct.Struct("<HBBBBQfIBB")       # F1 2020 to F1 22
LAP = struct.Struct("<IIHBHBHBHBfff15BHHBfB")
STATUS = struct.Struct("<5B3fHHBBHBBBb")
SESSION = struct.Struct("<BbbBHBbBHH")
SETUP = struct.Struct("<4B4f9B4fBf")
SETUP_FIELDS = ("front_wing", "rear_wing", "diff_on_throttle", "diff_off_throttle", "front_camber", "rear_camber",
                "front_toe", "rear_toe", "front_suspension", "rear_suspension", "front_anti_roll_bar",
                "rear_anti_roll_bar", "front_ride_height", "rear_ride_height", "brake_pressure", "brake_bias",
                "engine_braking", "rear_left_pressure", "rear_right_pressure", "front_left_pressure",
                "front_right_pressure")      # ballast and fuel load follow, not part of the driver's setup

# Per packet format: number of cars, per-car sizes, where the name is, exact packet sizes.
# A packet whose size differs is ignored, so a changed layout can't produce nonsense calls.
FORMATS = {
    2024: dict(cars=22, motion=60, telem=60, status=55, damage=42, wings=24, part=60, name=(7, 48),
               sizes={0: 1349, 1: 753, 2: 1285, 3: 45, 4: 1350, 5: 1133, 6: 1352, 7: 1239, 10: 953, 11: 1460, 13: 237,
                      14: 101}),
    2025: dict(cars=22, motion=60, telem=60, status=55, damage=46, wings=28, part=57, name=(7, 32),
               sizes={0: 1349, 1: 753, 2: 1285, 3: 45, 4: 1284, 5: 1133, 6: 1352, 7: 1239, 10: 1041, 11: 1460, 13: 273,
                      14: 101}),
    2026: dict(cars=24, motion=54, telem=59, status=59, damage=46, wings=28, part=60, name=(10, 32),
               sizes={0: 1325, 1: 926, 2: 1399, 3: 45, 4: 1470, 5: 1233, 6: 1448, 7: 1445, 10: 1133, 11: 1460, 13: 273,
                      14: 104, 16: 269}),
}
# Older games. Their packets are rewritten to the 2024 layout first (see _modern), so only the names differ here.
_OLD = dict(cars=22, motion=60, telem=60, status=55, damage=42, wings=24)
FORMATS |= {
    2020: dict(_OLD, part=54, name=(5, 48), sizes={0: 1464, 1: 251, 2: 1190, 3: 35, 4: 1213, 6: 1307, 7: 1344}),
    2021: dict(_OLD, part=56, name=(7, 48), sizes={0: 1464, 1: 625, 2: 970, 3: 36, 4: 1257, 6: 1347, 7: 1058, 10: 882, 11: 1155}),
    2022: dict(_OLD, part=56, name=(7, 48), sizes={0: 1464, 1: 632, 2: 972, 3: 40, 4: 1257, 6: 1347, 7: 1058, 10: 948, 11: 1155}),
    2023: dict(_OLD, part=58, name=(7, 48), sizes={0: 1349, 1: 644, 2: 1131, 3: 45, 4: 1306, 6: 1352, 7: 1239, 10: 953, 11: 1460}),
}
TRACKS = {1: "Paul Ricard", 8: "Hockenheim", 18: "Sochi", 21: "Bahrain short", 22: "Silverstone short", 23: "Austin short",
          24: "Suzuka short", 25: "Hanoi", 28: "Portimao",
          0: "Melbourne", 2: "Shanghai", 3: "Bahrain", 4: "Catalunya", 5: "Monaco", 6: "Montreal",
          7: "Silverstone", 9: "Hungaroring", 10: "Spa", 11: "Monza", 12: "Singapore", 13: "Suzuka",
          14: "Abu Dhabi", 15: "Austin", 16: "Brazil", 17: "Austria", 19: "Mexico", 20: "Baku",
          26: "Zandvoort", 27: "Imola", 29: "Jeddah", 30: "Miami", 31: "Las Vegas", 32: "Qatar",
          39: "Silverstone reverse", 40: "Austria reverse", 41: "Zandvoort reverse", 42: "Madrid"}
WEATHER = ["clear", "light cloud", "overcast", "light rain", "heavy rain", "storm"]
COMPOUNDS = {16: "soft", 17: "medium", 18: "hard", 7: "intermediate", 8: "wet"}
DAMAGE_PARTS = ["front left wing", "front right wing", "rear wing", "floor", "diffuser", "sidepod",
                "DRS fault", "ERS fault", "gearbox", "engine"]
ERS_MAX_J = 4_000_000


def _session_name(kind):
    if 1 <= kind <= 4:
        return "practice"
    if 5 <= kind <= 14:
        return "qualifying"
    if 15 <= kind <= 17:
        return "race"
    return "time trial" if kind == 18 else "other"


def _lap_type(session, status):
    return {2: "in lap", 3: "out lap"}.get(status, "") if session in ("practice", "qualifying") else ""


def _last_safe(kind, cars):
    """The last place that goes through. Only the first two parts of full qualifying drop anyone."""
    if cars < 18:
        return 0
    return {5: 10 + (cars - 10) // 2, 10: 10 + (cars - 10) // 2, 6: 10, 11: 10}.get(kind, 0)


def _old_kind(fmt, kind):
    """Older games number the races and time trial differently."""
    trial = 12 if fmt == 2020 else 13
    return 18 if kind == trial else kind + 5 if 10 <= kind < trial else kind


class Gaps:
    """How long ago was the car ahead at the spot where you are now?"""

    def __init__(self):
        self.trails, self.now = {}, {}

    def feed(self, t, places):
        """places: {car: metres since the start of the race}"""
        for car, at in places.items():
            trail = self.trails.setdefault(car, deque(maxlen=400))
            if trail and (at < trail[-1][0] - 5 or t < trail[-1][1]):       # went back in time
                trail.clear()
            if not trail or (t - trail[-1][1] >= 0.2 and at > trail[-1][0]):
                trail.append((at, t))
            self.now[car] = at, t

    def between(self, ahead, behind):
        """Seconds, or None if we didn't see it."""
        if ahead not in self.now or behind not in self.now:
            return None
        (at, t), front = self.now[behind], self.now[ahead]
        if not self.trails[ahead][0][0] <= at <= front[0] + 10:
            return None
        metres, times = zip(*self.trails[ahead], front)
        return max(0.0, t - float(np.interp(at, metres, times)))


def _wheels(v):
    """F1 sends rear-left, rear-right, front-left, front-right."""
    return (v[2], v[3], v[0], v[1])


class F1Decoder:
    def __init__(self):
        self.uid = None
        self.problem = None      # human-readable reason telemetry is being ignored
        self.samples = deque(maxlen=400)
        self._reset()

    def _reset(self):
        self.packets = {}
        self.names, self.numbers = {}, {}
        self.bests = {}          # car -> its best lap in ms, for sessions where that decides the order
        self.news = deque(maxlen=20)
        self.lights_out = None   # when the race started, until you move
        self.moved_at = 0.0      # when the cars were where they are now
        self.gaps = Gaps()
        self.action_at = None    # since when you hold the button you gave UDP Action 1 in the game

    def feed(self, data):
        if len(data) < HEADER.size:
            return
        fmt = int.from_bytes(data[:2], "little")
        layout, start = FORMATS.get(fmt), HEADER.size
        if not layout:
            self.problem = f"F1 is sending UDP format {fmt}. Set it to the year of your game."
            return
        if fmt < 2023:
            head, start = OLD_HEADER.unpack_from(data), OLD_HEADER.size
            packet_id, uid, t, player = head[4], head[5], head[6], head[8]
        else:
            head = HEADER.unpack_from(data)
            packet_id, uid, t, player = head[5], head[6], head[7], head[10]
        if packet_id not in layout["sizes"]:
            return
        if len(data) != layout["sizes"][packet_id]:
            self.problem = (f"Unexpected size for F1 packet {packet_id} (format {fmt}): got {len(data)}, "
                            f"expected {layout['sizes'][packet_id]}. A game update may have changed it.")
            return
        if player >= layout["cars"]:
            return
        if uid != self.uid:
            self.uid = uid
            self._reset()
        self.fmt, self.layout, self.player = fmt, layout, player
        body = data[start:]
        self.packets[packet_id] = self._modern(packet_id, body, t) if fmt < 2024 else body
        if packet_id == 2:
            laps = [LAP.unpack_from(self.packets[2], i * LAP.size) for i in range(layout["cars"])]
            self.gaps.feed(t, {i: l[11] for i, l in enumerate(laps) if l[13] and l[26] == 2 and l[11] > 0})
        elif packet_id == 4:
            at, length = layout["name"]
            for i in range(layout["cars"]):
                person = body[1 + i * layout["part"]:]
                self.names[i] = person[at: at + length].split(b"\0")[0].decode("utf-8", "replace")
                self.numbers[i] = person[at - 2]                # on the car; every format has it two places before the name
        elif packet_id == 0:
            self.moved_at = t
        elif packet_id == 3:
            self._event(body, t)
        elif packet_id == 11:                       # lap history, one car at a time
            car, best_lap, size = body[0], body[3], 11 if fmt < 2023 else 14
            self.bests[car] = struct.unpack_from("<I", body, 7 + size * (best_lap - 1))[0] if 1 <= best_lap <= 100 else 0
        elif packet_id == 6 and all(k in self.packets for k in ((1, 2, 7) if fmt < 2024 else (1, 2, 7, 13))):
            self.samples.append(self._sample(t))

    def _modern(self, packet_id, p, t):
        """A packet from F1 2020 to F1 23 in the layout of F1 24. What the old game doesn't have stays zero."""
        fmt, cars = self.fmt, range(self.layout["cars"])
        each = lambda size, change: b"".join(change(p[i * size:(i + 1) * size]) for i in cars)
        if packet_id == 1:
            new, step = bytearray(724), 5 if fmt == 2020 else 8
            new[:127] = p[:127]
            new[6] = _old_kind(fmt, p[6])
            for i in range(min(p[126], 20 if fmt == 2020 else 56)):
                s = p[127 + i * step:][:step]
                rain = [s[2], s[3], 0, s[4], 0, 100] if fmt == 2020 else s[2:]      # 2020 has no chance of rain, only the weather
                new[127 + i * 8:135 + i * 8] = bytes([_old_kind(fmt, s[0]), s[1], *rain])
            if fmt > 2020:
                new[653:656] = p[589:592]           # the pit window
            return bytes(new)
        if packet_id == 2:
            return self._old_laps(p)
        if packet_id == 7 and fmt == 2020:          # tyre wear and damage were still in here
            self.packets[10] = each(60, lambda c: struct.pack("<4f", *c[25:29]) + bytes(8) + c[36:39] + bytes(3) + c[39:40]
                                    + bytes([0, c[41], c[40]]) + bytes(8))
            return each(60, lambda c: c[:25] + c[29:32] + c[42:43] + bytes(8) + c[43:60] + bytes(1))
        if packet_id == 7 and fmt < 2023:
            return each(47, lambda c: c[:29] + bytes(8) + c[29:])
        if packet_id == 10 and fmt == 2021:
            return each(39, lambda c: c[:31] + bytes(1) + c[31:] + bytes(2))
        if packet_id == 6 and fmt == 2020:
            return each(58, lambda c: c[:20] + bytes(2) + c[20:])
        return p

    def _old_laps(self, p):
        fmt, laps = self.fmt, []
        for i in range(self.layout["cars"]):
            if fmt == 2020:
                last, now = (round(1000 * s) for s in struct.unpack_from("<ff", p, i * 53))
                self.bests[i] = round(1000 * struct.unpack_from("<f", p, i * 53 + 12)[0])
                dist, total = struct.unpack_from("<ff", p, i * 53 + 32)
                place, lap, pit, sector, invalid, penalties, grid, driver, result = p[i * 53 + 44:][:9]
                laps.append([last, now, *[0] * 8, dist, total, 0, place, lap, pit, 0, sector, invalid, penalties, 0, 0, 0, 0,
                             grid, driver, result, *[0] * 6])
                continue
            size, at = (50, 18) if fmt == 2023 else (43, 12)
            last, now = struct.unpack_from("<II", p, i * size)
            dist, total = struct.unpack_from("<ff", p, i * size + at)
            c = list(p[i * size + at + 12:][:size - at - 12])
            if fmt < 2023:
                c.insert(7, 0)                      # one count of warnings instead of two
            stop = c[17] + 256 * c[18]
            laps.append([last, now, *[0] * 8, dist, total, 0, *c[:14], 0, 0, stop, 0, 0, 0])
        return b"".join(LAP.pack(*l) for l in laps)

    def _gap(self, laps, ahead, behind):
        """Seconds between two cars. The game's own number can be 0.0 for someone far away, right after places change."""
        if ahead is None or behind is None:
            return None
        seen, told = self.gaps.between(ahead, behind), laps[behind][6] / 1000 + laps[behind][7] * 60
        return seen if seen is not None else told if told >= 0.05 else None

    def _event(self, p, t):
        """Race control. Every event is (kind, ...), see Engineer._news."""
        code, car = p[:4], p[4]
        who = (self._who(car), car == self.player)
        if code == b"FTLP":
            self.news.append(("fastest lap", *who, round(1000 * struct.unpack_from("<f", p, 5)[0])))
        elif code == b"RTMT" and (self.fmt <= 2024 or p[5] not in (2, 5, 9, 10)):      # those just finished or skipped it
            self.news.append(("out", *who))
        elif code == b"RDFL":
            self.news.append(("red flag",))
        elif code == b"SCAR" and car in (1, 2) and p[5] in (1, 3):      # from F1 24 on: it's coming in, or the race resumes
            self.news.append(("safety car", "virtual safety car" if car == 2 else "safety car", p[5] == 3))
        elif code == b"BUTN":
            held = struct.unpack_from("<I", p, 4)[0] & 0x00100000
            self.action_at = (self.action_at or time.monotonic()) if held else None
        elif code == b"LGOT" and 6 in self.packets:
            rolling = struct.unpack_from("<H", self.packets[6], self.player * self.layout["telem"])[0]
            self.lights_out = None if rolling else t

    def _run(self, kind, track):
        """What counts as one session. Starting a time trial lap over must not begin a new one."""
        return ("time trial", track) if kind == 18 else self.uid

    def _trial(self, which):
        """A time from the time trial packet: 0 = this session, 1 = personal best, 2 = rival."""
        p = self.packets.get(14, b"")
        size = len(p) // 3                          # a byte longer in 2026, the time and the end stay the same
        if not size or not p[(which + 1) * size - 1]:
            return 0
        return struct.unpack_from("<I", p, (which + 1) * size - 22)[0]

    def _sample(self, t):
        p, me = self.packets, self.player
        s = SESSION.unpack_from(p[1])
        lap = LAP.unpack_from(p[2], me * LAP.size)
        status = STATUS.unpack_from(p[7], me * self.layout["status"])
        speed, throttle, steer, brake = struct.unpack_from("<Hfff", p[6], me * self.layout["telem"])
        x, _, y = struct.unpack_from("<3f", p[0], me * self.layout["motion"]) if 0 in p else (None,) * 3
        session = _session_name(s[5])
        note = "pit stop" if lap[15] else "safety car" if p[1][124] else "not valid" if lap[18] \
            else _lap_type(session, lap[25])
        point = dict(
            game="F1", uid=self._run(s[5], s[6]), t=t, lap=lap[14], fraction=lap[10] / s[4] if s[4] else 0.0,
            lap_ms=lap[1], last_lap_ms=lap[0], note=note, track=TRACKS.get(s[6], "unknown"), length=s[4],
            session=session, position=lap[13], tyre=COMPOUNDS.get(status[14], "unknown"),
            speed=speed, throttle=throttle, brake=brake, x=x, y=y, sector=lap[17])
        if 13 not in p:                             # an older game: fine for comparing laps, not for setup advice
            return Point(**point)
        ratio, angle = struct.unpack_from("<4f", p[13], 64), struct.unpack_from("<4f", p[13], 80)
        mean = lambda a, b: math.degrees((abs(a) + abs(b)) / 2)
        setup = None
        if 5 in p:
            values = SETUP.unpack_from(p[5], me * SETUP.size)
            setup = {k: round(v, 3) for k, v in zip(SETUP_FIELDS, values)}
        if self.lights_out is not None and speed:
            if 0.05 < t - self.lights_out < 3:      # sooner is a jump start, later isn't a reaction
                self.news.append(("start", t - self.lights_out))
            self.lights_out = None
        return DriveSample(
            **point, steer=abs(steer), front_slip=mean(angle[2], angle[3]), rear_slip=mean(angle[0], angle[1]),
            front_ratio=max(abs(ratio[2]), abs(ratio[3])), rear_ratio=max(abs(ratio[0]), abs(ratio[1])), setup=setup)

    def _who(self, i):
        return {"name": self.names.get(i) or "unknown", "number": self.numbers.get(i, 0)}

    def _rival(self, laps, i):
        status = STATUS.unpack_from(self.packets[7], i * self.layout["status"])
        return {**self._who(i), "position": laps[i][13], "in_pit": laps[i][15] != 0,
                "drs_or_overtake_mode": self._drs(status) or self._overtake(i),
                "last_lap_ms": laps[i][0], "tyre": COMPOUNDS.get(status[14], "unknown"),
                "tyre_age_laps": status[15], "pit_stops": laps[i][16]}

    @staticmethod
    def _drs(status):
        return bool(status[11] or status[12])       # you may open it now, or in this many metres

    def _overtake(self, i):
        """The 2026 rules have an overtake mode instead of DRS."""
        return bool(16 in self.packets and self.packets[16][i * 10 + 4])

    def _near(self, laps):
        """The cars on track around you. In F1 a car that's in the garage or out of the race keeps its last place."""
        x, up, y, _, _, _, nose_x, _, nose_y = self._motion(self.player)
        others = []
        for i, lap in enumerate(laps):
            if i != self.player and lap[26] == 2 and lap[25] and not lap[15]:
                car_x, car_up, car_y, *_ = self._motion(i)
                if car_x or car_y:
                    others.append((i, car_x, car_y, car_up))
        return around((x, y, up), (nose_x, nose_y), others)

    def _motion(self, i):
        return struct.unpack_from("<6f3h", self.packets[0], i * self.layout["motion"])     # place, speed and nose, all x, height, y

    def snapshot(self):
        p = self.packets
        if not all(k in p for k in (1, 2, 6, 7, 10)):
            return None
        lay, me = self.layout, self.player
        s = p[1]
        weather, track_t, air_t, total_laps, length, kind, track, _, time_left, _ = SESSION.unpack_from(s)
        if s[14] or s[15]:                          # paused, or watching someone else
            return None
        laps = [LAP.unpack_from(p[2], i * LAP.size) for i in range(lay["cars"])]
        lap = laps[me]
        status = STATUS.unpack_from(p[7], me * lay["status"])
        ers = struct.unpack_from("<f", p[7], me * lay["status"] + 37)[0]
        dmg_at = me * lay["damage"]
        parts = p[10][dmg_at + lay["wings"]:][:len(DAMAGE_PARTS)]

        # Only running cars count, retired ones keep a stale position.
        by_pos = {l[13]: i for i, l in enumerate(laps) if l[13] and l[26] == 2}
        ahead, behind = by_pos.get(lap[13] - 1), by_pos.get(lap[13] + 1)

        rain = None
        if weather < 3:
            for i in range(min(s[126], 64)):
                sample = s[127 + i * 8: 135 + i * 8]
                if sample[0] == kind and sample[2] >= 3 and sample[7] >= 50:
                    rain = sample[1]
                    break
        session = _session_name(kind)
        race = session == "race"
        place = {l[13]: i for i, l in enumerate(laps) if l[13]}
        news = tuple(self.news)
        self.news.clear()
        return Snapshot(
            game="F1", session_id=self._run(kind, track), session=session, track=TRACKS.get(track, "unknown"),
            lap=lap[14], total_laps=total_laps if race else 0, time_left_s=time_left,
            lap_fraction=max(0.0, min(1.0, lap[10] / length)) if length else 0.0,
            position=lap[13], cars=sum(1 for l in laps if l[26] >= 2), last_lap_ms=lap[0],
            lap_invalid=bool(lap[18]), fuel=status[5],
            wear=_wheels(struct.unpack_from("<4f", p[10], dmg_at)),
            tyre_temp=_wheels(p[6][me * lay["telem"] + 34:][:4]),
            tyre=COMPOUNDS.get(status[14], "unknown"), tyre_age=status[15],
            in_pit=lap[15] != 0, pit_stops=lap[16], pit_stop_ms=lap[29],
            to_serve="drive-through" if lap[22] else "stop-go" if lap[23] else "",
            flag={1: "green", 2: "blue", 3: "yellow"}.get(status[16], ""),
            safety_car={1: "safety car", 2: "virtual safety car"}.get(s[124], ""),
            finished=lap[26] == 3, penalties_s=lap[19], warnings=lap[21],
            damage={n: v for n, v in zip(DAMAGE_PARTS, parts) if v},
            gap_ahead_s=self._gap(laps, ahead, me) if race else None,
            gap_behind_s=self._gap(laps, me, behind) if race else None,
            car_ahead=self._rival(laps, ahead) if race and ahead is not None else None,
            car_behind=self._rival(laps, behind) if race and behind is not None else None,
            lap_type=_lap_type(session, lap[25]),
            best_ms=self._trial(0) if kind == 18 and self.fmt > 2023 else 0 if race else self.bests.get(me, 0),
            record_ms=self._trial(1) if kind == 18 else 0, rival_ms=self._trial(2) if kind == 18 else 0,
            fastest_ms=min((ms for ms in self.bests.values() if ms), default=0) if session == "qualifying" else 0,
            next_ms=self.bests.get(place.get(lap[13] - 1), 0) if session == "qualifying" else 0,
            last_safe=_last_safe(kind, len(place)), news=news, car=f"F1 {self.fmt}" if self.fmt < 2024 else "",
            weather=WEATHER[weather] if weather < len(WEATHER) else "unknown", rain_in_min=rain,
            track_temp=track_t, air_temp=air_t, ers_percent=round(100 * ers / ERS_MAX_J),
            clock=self.moved_at, speed=struct.unpack_from("<H", p[6], me * lay["telem"])[0], place=self._motion(me)[:3:2] if 0 in p else None,
            near=() if kind == 18 else self._near(laps) if 0 in p else None,          # the others in time trial are ghosts
            pit_window=(s[653], s[654]) if s[653] else None, pit_rejoin=s[655] if s[653] else 0, overtake_ready=self._overtake(me),
            drs=self._drs(status))


class F1Source:
    def __init__(self, host="127.0.0.1", port=20777):
        self.host, self.sock = host, self._open(host, port)
        self.decoder = F1Decoder()
        self.last_seen = 0.0
        self.guests = []         # other games that can send to this port, see games.py

    @staticmethod
    def _open(host, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        try:
            sock.bind((host, port))
        except OSError:
            sock.close()
            raise
        sock.setblocking(False)
        return sock

    def listen(self, host):
        """127.0.0.1 only hears games on this PC, 0.0.0.0 also a console on your network."""
        if host == self.host:
            return
        old, port, self.host = self.host, self.sock.getsockname()[1], host
        self.sock.close()
        try:
            self.sock = self._open(host, port)
        except OSError:
            self.sock = self._open(old, port)
            raise

    def poll(self):
        while True:
            try:
                data = self.sock.recv(4096)
            except BlockingIOError:
                break
            except ConnectionResetError:
                continue
            if guest := next((g for g in self.guests if g.takes(data)), None):
                guest.feed(data)
                continue
            self.last_seen = time.monotonic()
            self.decoder.feed(data)
        if time.monotonic() - self.last_seen > 2:
            return None
        return self.decoder.snapshot()


# ---------------------------------------------------------------- Assetto Corsa

I, F, W = ctypes.c_int32, ctypes.c_float, ctypes.c_wchar


class ACPhysics(ctypes.Structure):
    _pack_ = 4
    _layout_ = "ms"
    _fields_ = [("packetId", I), ("gas", F), ("brake", F), ("fuel", F), ("gear", I), ("rpms", I),
                ("steerAngle", F), ("speedKmh", F), ("velocity", F * 3), ("accG", F * 3),
                ("wheelSlip", F * 4), ("wheelLoad", F * 4), ("wheelsPressure", F * 4),
                ("wheelAngularSpeed", F * 4), ("tyreWear", F * 4), ("tyreDirtyLevel", F * 4),
                ("tyreCoreTemperature", F * 4), ("camberRAD", F * 4), ("suspensionTravel", F * 4),
                ("drs", F), ("tc", F), ("heading", F), ("pitch", F), ("roll", F), ("cgHeight", F),
                ("carDamage", F * 5), ("numberOfTyresOut", I), ("pitLimiterOn", I), ("abs", F),
                ("kersCharge", F), ("kersInput", F), ("autoShifterOn", I), ("rideHeight", F * 2),
                ("turboBoost", F), ("ballast", F), ("airDensity", F), ("airTemp", F), ("roadTemp", F)]


class ACGraphics(ctypes.Structure):
    _pack_ = 4
    _layout_ = "ms"
    _fields_ = [("packetId", I), ("status", I), ("session", I), ("currentTime", W * 15),
                ("lastTime", W * 15), ("bestTime", W * 15), ("split", W * 15), ("completedLaps", I),
                ("position", I), ("iCurrentTime", I), ("iLastTime", I), ("iBestTime", I),
                ("sessionTimeLeft", F), ("distanceTraveled", F), ("isInPit", I),
                ("currentSectorIndex", I), ("lastSectorTime", I), ("numberOfLaps", I),
                ("tyreCompound", W * 33), ("replayTimeMultiplier", F), ("normalizedCarPosition", F),
                ("carCoordinates", F * 3), ("penaltyTime", F), ("flag", I), ("idealLineOn", I),
                ("isInPitLane", I)]


class ACStatic(ctypes.Structure):
    _pack_ = 4
    _layout_ = "ms"
    _fields_ = [("smVersion", W * 15), ("acVersion", W * 15), ("numberOfSessions", I), ("numCars", I),
                ("carModel", W * 33), ("track", W * 33), ("playerName", W * 33), ("playerSurname", W * 33),
                ("playerNick", W * 33), ("sectorCount", I), ("maxTorque", F), ("maxPower", F), ("maxRpm", I),
                ("maxFuel", F), ("suspensionMaxTravel", F * 4), ("tyreRadius", F * 4), ("maxTurboBoost", F),
                ("airTemp", F), ("roadTemp", F), ("penaltiesEnabled", I), ("aidFuelRate", F), ("aidTireRate", F),
                ("aidMechanicalDamage", F), ("aidAllowTyreBlankets", I), ("aidStability", F),
                ("aidAutoClutch", I), ("aidAutoBlip", I), ("hasDRS", I), ("hasERS", I), ("hasKERS", I),
                ("kersMaxJ", F), ("engineBrakeSettingsCount", I), ("ersPowerControllerCount", I),
                ("trackSPlineLength", F)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenFileMappingW.restype = wintypes.HANDLE
_k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
_k32.MapViewOfFile.restype = ctypes.c_void_p
_k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


def read_shared(name, size):
    """Copy the start of a block of shared memory. Opens an existing block only, never creates one."""
    handle = _k32.OpenFileMappingW(4, False, name)
    if not handle:
        return None
    try:
        view = _k32.MapViewOfFile(handle, 4, 0, 0, size)
        if not view:
            return None
        try:
            return ctypes.string_at(view, size)
        finally:
            _k32.UnmapViewOfFile(view)
    finally:
        _k32.CloseHandle(handle)


def _read_shared(name, kind):
    data = read_shared(name, ctypes.sizeof(kind))
    return kind.from_buffer_copy(data) if data else None


class ACSource:
    id, name, problem = "ac", "Assetto Corsa", None
    SESSIONS = {0: "practice", 1: "qualifying", 2: "race", 3: "time trial", 4: "time trial"}
    FLAGS = {1: "blue", 2: "yellow", 3: "black", 5: "chequered", 6: "penalty"}

    def __init__(self, prefix="Local\\acpmf_"):
        self.prefix = prefix
        self.packet, self.changed = None, 0.0
        self.samples = deque(maxlen=400)
        self.out = self.cut = False                 # on the way out of the pits, went off the track this lap
        self.fraction, self.lap_ms = 0.0, 0

    def poll(self):
        g = _read_shared(self.prefix + "graphics", ACGraphics)
        if not g or g.status != 2:                  # 2 = live (not menu, replay or pause)
            return None
        now = time.monotonic()
        if g.packetId != self.packet:
            self.packet, self.changed = g.packetId, now
        elif now - self.changed > 2:                # game stopped updating
            return None
        p = _read_shared(self.prefix + "physics", ACPhysics)
        st = _read_shared(self.prefix + "static", ACStatic)
        if not p or not st:
            return None
        session = self.SESSIONS.get(g.session, "other")
        uid = (st.carModel, st.track, g.session)
        in_pit = bool(g.isInPit or g.isInPitLane)
        # The game doesn't say these two, so work them out. The lap count can stay the same over the line.
        if in_pit:
            self.out = True
        elif self.fraction - g.normalizedCarPosition > 0.5:
            self.out = False
        if g.iCurrentTime < self.lap_ms:            # a new lap, or started over
            self.cut = False
        self.cut = self.cut or (p.numberOfTyresOut > 3 and not in_pit)
        self.fraction, self.lap_ms = g.normalizedCarPosition, g.iCurrentTime
        lap_type = "out lap" if self.out and not in_pit and session != "race" else ""
        self.samples.append(Point(
            game="Assetto Corsa", uid=uid, t=now, lap=g.completedLaps + 1, fraction=g.normalizedCarPosition,
            lap_ms=g.iCurrentTime, last_lap_ms=g.iLastTime, 
            note="pit stop" if in_pit else "not valid" if self.cut else lap_type,
            track=st.track, length=st.trackSPlineLength, session=session, position=g.position, tyre=g.tyreCompound,
            speed=p.speedKmh, throttle=p.gas, brake=p.brake, x=g.carCoordinates[0], y=g.carCoordinates[2],
            sector=g.currentSectorIndex))
        parts = ("front", "rear", "left side", "right side", "centre")
        return Snapshot(
            game="Assetto Corsa", session_id=uid, session=session,
            track=st.track, lap=g.completedLaps + 1,
            total_laps=g.numberOfLaps if session == "race" else 0,
            time_left_s=max(0.0, g.sessionTimeLeft / 1000),
            lap_fraction=max(0.0, min(1.0, g.normalizedCarPosition)),
            position=g.position, cars=st.numCars, last_lap_ms=g.iLastTime,
            fuel=p.fuel, fuel_unit="litres", wear=tuple(max(0.0, 100 - w) for w in p.tyreWear),
            tyre_temp=tuple(p.tyreCoreTemperature), tyre=g.tyreCompound,
            in_pit=in_pit, lap_invalid=self.cut, lap_type=lap_type,
            best_ms=g.iBestTime if session != "race" and 0 < g.iBestTime < 3_600_000 else 0, flag=self.FLAGS.get(g.flag, ""),
            finished=g.flag == 5, penalties_s=int(g.penaltyTime),
            damage={n: round(d) for n, d in zip(parts, p.carDamage) if d >= 1},
            track_temp=p.roadTemp, air_temp=p.airTemp, car=st.carModel, missing=("gaps", "forecast", "radar"),
            clock=now, speed=p.speedKmh)

    def stop(self):
        """Called while another game is chosen."""
