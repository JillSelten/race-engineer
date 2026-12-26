"""Live data from the racing games that aren't F1 or the first Assetto Corsa (those are in telemetry.py).

Each game has a table of the values we need and where they are, taken from the game's own published data format.
A game that doesn't share something says so in `missing`, so the engineer never makes it up.

Every place is turned into a map seen from above: x to the right, y down. Some games count the other way up, those get a minus.
Which way a car points (its nose) follows CrewChief's rules for left and right, checked against the game's own description where it has one.
"""
import ctypes
import math
import re
import socket
import struct
import time
from collections import deque
from ctypes import wintypes
from types import SimpleNamespace

import numpy as np

from telemetry import SIGHT, Near, Point, Snapshot, around, read_shared

# What the driver can choose, and what they have to do in the game first.
GAMES = {
    "auto": ("Whichever game is running", "This finds every game except Gran Turismo 7. Choose that one yourself."),
    "f1": ("F1 2020 to F1 25", "Turn on UDP Telemetry in the game's Telemetry Settings."),
    "ac": ("Assetto Corsa", ""),
    "acc": ("Assetto Corsa Competizione", ""),
    "evo": ("Assetto Corsa EVO", ""),
    "r3e": ("RaceRoom", ""),
    "iracing": ("iRacing", ""),
    "lmu": ("Le Mans Ultimate", "Turn on Enable Plugins under Settings, Gameplay. Then restart the game."),
    "rf2": ("rFactor 2", "This game needs the free rFactor 2 Shared Memory Map Plugin."),
    "ams2": ("Automobilista 2 or Project CARS 2", "Turn on Shared Memory in the game's options and choose Project CARS 2."),
    "forza": ("Forza Motorsport or Horizon", "Turn on Data Out in the game's settings, with IP address 127.0.0.1 and port 20777. I learn the track on your first full lap."),
    "gt7": ("Gran Turismo 7", "Your PlayStation has to be on the same network as this PC. If Windows asks, let Race Engineer through the firewall. I learn the track on your first full lap."),
    "dirt": ("DiRT Rally, DiRT 4 or GRID", "The game needs a change in its settings file. The Race Engineer page on GitHub shows which one."),
}


class Table:
    """Reads values out of a block of bytes: "lap 12i" is a number at byte 12, "temp 40f*4" four in a row, s and u are text."""

    def __init__(self, text):
        self.fields = {}
        for name, at, kind, many in re.findall(r"(\w+) (\d+)([a-zA-Z])(?:\*(\d+))?", text):
            many = int(many or 1)
            self.fields[name] = int(at), kind, struct.Struct(f"<{2 * many}s" if kind == "u" else f"<{many}{kind}")
        self.size = max(at + s.size for at, _, s in self.fields.values())

    def read(self, data, base=0):
        out = SimpleNamespace()
        for name, (at, kind, form) in self.fields.items():
            value = form.unpack_from(data, base + at)
            if kind == "s":
                value = value[0].split(b"\0")[0].decode("utf-8", "replace").strip()
            elif kind == "u":
                value = value[0].decode("utf-16-le", "replace").split("\0")[0].strip()
            elif len(value) == 1:
                value = value[0]
            setattr(out, name, value)
        return out


def ms(seconds):
    """Milliseconds, or 0 for the many ways games say "no time"."""
    return round(seconds * 1000) if 0 < seconds < 3600 else 0


def ms_or_none(value):
    return value if 0 < value < 3_600_000 else 0


def share(value):
    return min(1.0, max(0.0, value))


def together(*names):
    """Track and layout as one name, without saying a word twice."""
    out = ""
    for name in names:
        name = name.replace("_", " ").strip()
        if out.lower() in name.lower():
            out = name
        elif name.lower() not in out.lower():
            out = f"{out} {name}"
    return out


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", ctypes.c_long),
                ("flags", wintypes.DWORD), ("name", ctypes.c_wchar * 260)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_programs = {"at": -math.inf, "names": set()}


def running(start):
    """Is there a program whose name starts like this? For games that use the same shared memory."""
    if time.monotonic() - _programs["at"] > 3:
        names, entry = set(), ProcessEntry(size=ctypes.sizeof(ProcessEntry))
        handle = _k32.CreateToolhelp32Snapshot(2, 0)
        more = _k32.Process32FirstW(handle, ctypes.byref(entry))
        while more:
            names.add(entry.name.lower())
            more = _k32.Process32NextW(handle, ctypes.byref(entry))
        _k32.CloseHandle(handle)
        _programs.update(at=time.monotonic(), names=names)
    return any(name.startswith(start) for name in _programs["names"])


class Source:
    """One game. poll() gives a Snapshot while you're driving and leaves what the lap comparison needs in samples."""
    id = name = ""
    missing = ("forecast",)
    problem = None
    measures = True                                     # work out the track length if the game doesn't give it

    def __init__(self):
        self.samples = deque(maxlen=400)
        self.uid = self.stamp = None
        self.changed = 0.0
        self.before, self.way = None, 3                 # your last place, and whether you drive the way your nose points
        self._fresh()

    def _fresh(self):
        self.out = self.was_in = self.grid = False      # on the way out of the pits, in them just now, still behind the first start line
        self.stops, self.still, self.stood = 0, None, 0.0
        self.fraction, self.seen_at = None, 0.0
        self.metres = self.part = 0.0                   # to measure the track in games that don't give its length

    def read(self, now):
        """What _done needs, or None if you're not driving."""
        raise NotImplementedError

    def stop(self):
        """Called while another game is chosen."""

    def poll(self):
        now = time.monotonic()
        seen = self.read(now)
        return self._done(now, **seen) if seen else None

    def _done(self, now, *, session, uid, lap, fraction, lap_ms, speed, throttle, brake, in_pit=False, place=(None, None), sector=0,
              length=0.0, stamp=None, last_lap_ms=0, track="", position=0, tyre="", lap_invalid=False, safety_car="", game="",
              up=0.0, nose=None, others=(), near=None, spot=None, clock=None, **more):
        """Fills in what no game says itself, and makes the Snapshot and the Point."""
        if stamp is not None:                           # some games leave their last values behind
            if stamp != self.stamp:
                self.stamp, self.changed = stamp, now
            elif now - self.changed > 2:
                return None
        race = session == "race"
        if uid != self.uid:
            self.uid = uid
            self._fresh()
            self.grid = race and lap <= 1 and fraction > 0.5 and lap_ms < 20000
        if in_pit:
            self.out = True
        elif self.fraction is not None and self.fraction - fraction > 0.5:
            self.out = False
        self.grid = self.grid and fraction > 0.5
        if race and in_pit and speed < 2:
            self.still = self.still or now
            self.stood = now - self.still
        else:
            self.still = None
            if self.was_in and not in_pit:
                self.stops, self.stood = self.stops + (self.stood > 1), 0.0
        self.was_in = in_pit
        if not length and self.measures and self.fraction is not None:
            step, took = fraction - self.fraction, now - self.seen_at
            if 0 < step < 0.05 and took < 0.5:
                self.metres, self.part = self.metres + speed / 3.6 * took, self.part + step
            length = self.metres / self.part if self.part > 0.3 else 0.0
        self.fraction, self.seen_at = fraction, now
        fraction -= self.grid                           # like F1: before the first line is less than nothing
        if nose:
            near = self._look_around(place, up, nose, others)
        lap_type = "out lap" if self.out and not in_pit and not race else ""
        note = "pit stop" if in_pit else "safety car" if safety_car else "not valid" if lap_invalid else lap_type
        game = game or self.name
        self.samples.append(Point(
            game=game, uid=uid, t=now, lap=lap, fraction=fraction, lap_ms=lap_ms, last_lap_ms=last_lap_ms, note=note, track=track,
            length=length, session=session, position=position, tyre=tyre, speed=speed, throttle=share(throttle), brake=share(brake),
            x=place[0], y=place[1], sector=sector))
        return Snapshot(**{
            "game": game, "session_id": uid, "session": session, "track": track, "lap": lap, "lap_fraction": share(fraction),
            "position": position, "last_lap_ms": last_lap_ms, "lap_invalid": lap_invalid, "in_pit": in_pit, "tyre": tyre,
            "safety_car": safety_car, "lap_type": lap_type, "fuel_unit": "litres", "missing": self.missing, "pit_stops": self.stops,
            "pit_stop_ms": round(1000 * self.stood), "clock": now if clock is None else clock, "speed": speed,
            "place": spot or place if near is not None else None, "near": near, **more})

    def _look_around(self, place, up, nose, others):
        """Left and right are certain. Front and back are checked against the way you drive, so a mistake there corrects itself."""
        near = around((*place, up), nose, others)
        dx, dy = (place[0] - self.before[0], place[1] - self.before[1]) if self.before else (0, 0)
        self.before, along, size = place, dx * nose[0] + dy * nose[1], math.hypot(dx, dy) * math.hypot(*nose)
        if math.hypot(dx, dy) > 0.5 and abs(along) > 0.9 * size:
            self.way = max(-20, min(20, self.way + (1 if along > 0 else -1)))
        return near if self.way > 0 else tuple(car._replace(ahead=-car.ahead) for car in near)


# ---------------------------------------------------------------- RaceRoom

R3E = Table("""
major 0i  cars_at 8i  car_size 12i  paused 20i  menus 24i  replay 28i  clock 48d  place 56d*3  track 600s*64  layout 664s*64  length 736f
session 780i  iteration 784i  format 788i  laps 812i  left 820f  window 836i  window_to 844i  in_pit 848i  stops 920i  yellow 932i
blue 964i  black 968i  position 988i  finish 996i  drive_through 1004f  stop_go 1008f  completed 1028i  valid 1032i  sector 1036i
fraction 1044f  leader_best 1048f  best 1068f  last 1084f  now 1100f  ahead 1124f  behind 1128f  model 1268i  control 1388i
speed 1392f  yaw 1432f  fuel 1456f  throttle 1500f  brake 1508f  wear 1680f*4  temp0 1744f*3  temp1 1768f*3  temp2 1792f*3
temp3 1816f*3  tyre 1848i  engine 1984f  gearbox 1988f  aero 1992f  suspension 1996f  cars 2008i""")
R3E_CAR = Table("name 0s*64  id 92i  finish 128i  place 132i  spot 148f*3  in_pit 224i")


class RaceRoom(Source):
    id, name = "r3e", "RaceRoom"
    page, size = "$R3E", 2012 + 128 * 328
    SESSIONS = {0: "practice", 1: "qualifying", 2: "race", 3: "practice"}
    TYRES = {2: "soft", 3: "medium", 4: "hard"}

    def read(self, now):
        data = read_shared(self.page, self.size)
        if not data:
            self.problem = None
            return None
        s = R3E.read(data)
        if (s.major, s.cars_at, s.car_size) != (3, 2008, 328):
            self.problem = "A RaceRoom update changed its data, so I can't read it yet." if s.major else None
            return None
        self.problem = None
        if s.paused or s.menus or s.replay or s.control == 3 or s.session not in self.SESSIONS:
            return None
        session, by_laps = self.SESSIONS[s.session], s.format == 1
        race = session == "race"
        near, others = {}, []
        for i in range(max(0, min(s.cars, 128))):
            car = R3E_CAR.read(data, 2012 + 328 * i)
            if car.place != s.position and car.in_pit < 1 and car.finish < 1:
                others.append((car.id, car.spot[0], -car.spot[2], car.spot[1]))
            if race and abs(car.place - s.position) == 1:
                near[car.place - s.position] = {"name": car.name, "position": car.place}
        gap = lambda value: abs(value) if race and value not in (0, -1) else None
        hurt = {"engine": s.engine, "gearbox": s.gearbox, "aero": s.aero, "suspension": s.suspension}
        return dict(
            session=session, uid=(s.track, s.layout, s.model, s.session, s.iteration), track=together(s.track, s.layout), car=f"car {s.model}",
            lap=max(0, s.completed) + 1, fraction=share(s.fraction), lap_ms=ms(s.now), last_lap_ms=ms(s.last), best_ms=0 if race else ms(s.best),
            speed=s.speed * 3.6, throttle=s.throttle, brake=s.brake, length=max(0.0, s.length), clock=s.clock,
            place=(s.place[0], -s.place[2]), up=s.place[1], nose=(-math.sin(s.yaw), math.cos(s.yaw)), others=others,
            sector=max(0, s.sector), position=max(0, s.position), cars=max(0, s.cars), in_pit=s.in_pit > 0, pit_stops=max(0, s.stops),
            total_laps=max(0, s.laps) if race and by_laps else 0, time_left_s=0.0 if by_laps else max(0.0, s.left), extra_lap=s.format == 2,
            lap_invalid=s.valid == 0, fuel=max(0.0, s.fuel), wear=tuple(100 * (1 - share(w)) if w >= 0 else 0.0 for w in s.wear),
            tyre_temp=tuple(max(0.0, sum(t) / 3) for t in (s.temp0, s.temp1, s.temp2, s.temp3)), tyre=self.TYRES.get(s.tyre, ""),
            flag="black" if s.black > 0 else "blue" if s.blue > 0 else "yellow" if s.yellow > 0 else "", finished=s.finish == 1,
            to_serve="drive-through" if s.drive_through >= 0 else "stop-go" if s.stop_go >= 0 else "",
            pit_open=s.window == 2, pit_closes=s.window_to if s.window == 2 and by_laps else 0,
            damage={part: round(100 * (1 - v)) for part, v in hurt.items() if 0 <= v <= 0.99},
            gap_ahead_s=gap(s.ahead), gap_behind_s=gap(s.behind), car_ahead=near.get(-1), car_behind=near.get(1),
            fastest_ms=ms(s.leader_best) if session == "qualifying" else 0)


# ---------------------------------------------------------------- rFactor 2 and Le Mans Ultimate, which share an engine

RF_INFO = Table("track 0s*64  session 64i  now 68d  end 76d  laps 84i  length 88d  cars 104i  phase 108B  live 115B  rain 220d  air 228d  road 236d")
RF_CAR = Table("id 0i  vehicle 36s*64  laps 100h  sector 102b  finish 103b  dist 104d  best 144d  last 168d  stops 192h  penalties 194h  "
               "in_pits 198B  place 199B  behind 232d  started 256d  flag 504B  counts 506B  garage 507B")
RF_OTHER = Table("id 0i  name 4s*32  finish 103b  best 144d  mine 196B  in_pits 198B  place 199B  behind 232d")
RF_SPOT = Table("id 0i  place 160d*3")
RF_WHEELS = Table("now 12d  place 160d*3  velocity 184d*3  throttle 388d  brake 396d  fuel 524d  tyre 620s*18  dents 544B*8  "
                  "side 232d*3  back 280d*3  wear0 1000d  wear1 1260d  wear2 1520d  wear3 1780d  temp0 976d*3  temp1 1236d*3  temp2 1496d*3  temp3 1756d*3")


class RFactor(Source):
    id, name = "rf2", "rFactor 2"
    scoring, telemetry = "$rFactor2SMMP_Scoring$", "$rFactor2SMMP_Telemetry$"

    @staticmethod
    def _whole(name, size):
        """The plugin counts up before and after writing, so equal counts mean nothing changed halfway."""
        for _ in range(5):
            data = read_shared(name, size)
            if not data or data[:4] == data[4:8]:
                return data
        return None

    def pages(self):
        """(race data, where the session is, where its cars are, room for cars) and the same for the car data."""
        a, b = self._whole(self.scoring, 560 + 128 * 584), self._whole(self.telemetry, 16 + 128 * 1888)
        return (a, 12, 560, 128, b, 16, min(128, max(0, struct.unpack_from("<i", b, 12)[0]))) if a and b else None

    def read(self, now):
        if not (pages := self.pages()):
            return None
        data, info_at, cars_at, room, wheels, wheels_at, count = pages
        info = RF_INFO.read(data, info_at)
        cars = [RF_OTHER.read(data, cars_at + 584 * i) for i in range(max(0, min(info.cars, room)))]
        mine = next((i for i, car in enumerate(cars) if car.mine), None)
        if not info.live or info.phase == 9 or mine is None:
            return None
        me = RF_CAR.read(data, cars_at + 584 * mine)
        spots = {(car := RF_SPOT.read(wheels, wheels_at + 1888 * i)).id: (wheels_at + 1888 * i, car.place) for i in range(count)}
        at = spots.get(me.id, (None,))[0]
        if at is None or info.length <= 0:
            return None
        t = RF_WHEELS.read(wheels, at)
        kind, race = info.session, info.session >= 10
        session = "race" if race else "qualifying" if 5 <= kind <= 8 else "practice"
        speed, late = math.hypot(*t.velocity), min(0.5, max(0.0, t.now - info.now))     # places come 5 times a second, so fill in between
        around = (me.dist / info.length) % 1
        near = {car.place - me.place: car for car in cars if abs(car.place - me.place) == 1 and car.finish == 0} if race else {}
        rival = lambda side: {"name": near[side].name, "position": near[side].place, "in_pit": bool(near[side].in_pits)} if side in near else None
        others = [(car.id, x, -z, y) for car in cars if car.id in spots and car.id != me.id and not car.in_pits and car.finish == 0
                  for x, y, z in (spots[car.id][1],)]
        dents = {"front": max(t.dents[0], t.dents[1], t.dents[7]), "right side": t.dents[2], "rear": max(t.dents[3:6]), "left side": t.dents[6]}
        timed = 0 < info.end < 1e6
        in_pit = bool(me.in_pits or me.garage)
        return dict(
            session=session, uid=(info.track, me.vehicle, kind), track=info.track, car=me.vehicle, lap=me.laps + 1,
            fraction=min(0.9999, around + speed * late / info.length), lap_ms=ms(info.now + late - me.started), last_lap_ms=ms(me.last),
            best_ms=0 if race else ms(me.best), speed=speed * 3.6, throttle=t.throttle, brake=t.brake, clock=t.now,
            place=(t.place[0], -t.place[2]), up=t.place[1], nose=(-t.side[2], t.back[2]), others=others,      # its z points out of the back
            length=info.length, sector={1: 0, 2: 1}.get(me.sector, 2), position=me.place, cars=len(cars), in_pit=in_pit,
            pit_stops=max(0, me.stops), total_laps=info.laps if race and 0 < info.laps < 10000 else 0,
            time_left_s=max(0.0, info.end - info.now) if timed else 0.0, lap_invalid=not race and not in_pit and me.counts < 2,
            fuel=t.fuel, wear=tuple(100 * (1 - share(w)) for w in (t.wear0, t.wear1, t.wear2, t.wear3)),
            tyre_temp=tuple(max(0.0, sum(k) / 3 - 273.15) for k in (t.temp0, t.temp1, t.temp2, t.temp3)), tyre=t.tyre,
            flag="blue" if me.flag == 6 else "penalty" if me.penalties > 0 else "", safety_car="safety car" if info.phase == 6 and race else "",
            finished=me.finish == 1, damage={part: 20 * v for part, v in dents.items() if v},
            gap_ahead_s=abs(me.behind) or None if race and -1 in near else None,
            gap_behind_s=abs(near[1].behind) or None if 1 in near else None, car_ahead=rival(-1), car_behind=rival(1),
            fastest_ms=min((ms(car.best) for car in cars if ms(car.best)), default=0) if session == "qualifying" else 0,
            weather="heavy rain" if info.rain > 0.5 else "light rain" if info.rain > 0.03 else "dry", track_temp=info.road, air_temp=info.air)


class LeMans(RFactor):
    """The same blocks as rFactor 2, but the game shares them itself and all in one piece."""
    id, name = "lmu", "Le Mans Ultimate"
    page = "LMU_Data"

    def pages(self):
        data = read_shared(self.page, 324_820)
        if not data or not data[128_466]:                # sitting in a car?
            return None
        return data, 1632, 2192, 104, data, 128_468, min(104, data[128_464])


# ---------------------------------------------------------------- Automobilista 2 and Project CARS 2

AMS2 = Table("""
game 8I  session 12I  race 16I  me 20i  cars 24i  car 6444s*64  laps 6572I  track 6576s*64  layout 6640s*64  length 6704f  invalid 6712B
best 6716f  last 6720f  now 6724f  ahead 6728f  behind 6732f  left 6740f  flag 6800I  pit 6808I  schedule 6812I  fuel 6840f  tank 6844f
speed 6848f  brake 6860f  throttle 6864f  turned 6908f*3  pits 9776i*64  temp 7072f*4  wear 7136f*4  aero 7284f  engine 7288f  air 7292f  road 7296f  rain 7300f
sequence 7320I""")
AMS2_CAR = Table("active 0B  name 1s*64  place 68f*3  dist 80f  position 84I  lap 92I  sector 96i")


class Automobilista(Source):
    id, name = "ams2", "Automobilista 2"
    page = "$pcars2$"
    SESSIONS = {1: "practice", 2: "practice", 3: "qualifying", 4: "race", 5: "race", 6: "time trial"}
    FLAGS = {2: "blue", 6: "yellow", 7: "yellow", 10: "black"}

    def __init__(self):
        super().__init__()
        self.in_ms = False

    def read(self, now):
        for _ in range(5):
            data = read_shared(self.page, AMS2.size)
            if not data:
                return None
            s = AMS2.read(data)
            if s.sequence % 2 == 0:                     # odd while the game is writing
                break
        else:
            return None
        if s.game != 2 or s.session not in self.SESSIONS or not 0 <= s.me < 64 or s.length <= 0:
            return None
        session = self.SESSIONS[s.session]
        race = session == "race"
        me = AMS2_CAR.read(data, 28 + 100 * s.me)
        near, others = {}, []
        for i in range(max(0, min(s.cars, 64))):
            car = AMS2_CAR.read(data, 28 + 100 * i)
            if car.active and i != s.me and any(car.place) and not s.pits[i]:
                others.append((i, car.place[0], -car.place[2], car.place[1]))
            if race and car.active and abs(car.position - me.position) == 1:
                near[car.position - me.position] = {"name": car.name, "position": car.position}
        self.in_ms = s.left > 86400 or (self.in_ms and s.left > 0)      # the format says milliseconds, the game sends seconds
        gap = lambda value, side: value if side in near and value > 0 else None
        return dict(
            game="Project CARS 2" if running("pcars2") else "", stamp=s.sequence, session=session, uid=(s.track, s.layout, s.car, session),
            track=together(s.track, s.layout), car=s.car, lap=max(1, me.lap), fraction=share(me.dist / s.length), lap_ms=ms(s.now),
            last_lap_ms=ms(s.last), best_ms=0 if race else ms(s.best), speed=s.speed * 3.6, throttle=s.throttle, brake=s.brake,
            place=(me.place[0], -me.place[2]), up=me.place[1], nose=(-math.sin(s.turned[1]), math.cos(s.turned[1])),
            others=() if session == "time trial" else others, length=s.length, sector=max(0, me.sector), position=me.position, cars=max(0, s.cars), in_pit=s.pit != 0,
            total_laps=s.laps if race else 0, time_left_s=max(0.0, s.left) / (1000 if self.in_ms else 1), lap_invalid=bool(s.invalid),
            fuel=s.fuel * s.tank, wear=tuple(min(100.0, 200 * share(w)) for w in s.wear),      # at half the scale the tyre is finished
            tyre_temp=s.temp, flag=self.FLAGS.get(s.flag, ""), finished=s.race == 3, to_serve={5: "drive-through", 6: "stop-go"}.get(s.schedule, ""),
            damage={part: round(100 * share(v)) for part, v in (("aero", s.aero), ("engine", s.engine)) if v > 0.01},
            gap_ahead_s=gap(s.ahead, -1), gap_behind_s=gap(s.behind, 1), car_ahead=near.get(-1), car_behind=near.get(1),
            weather="heavy rain" if s.rain > 0.5 else "light rain" if s.rain > 0.03 else "dry", track_temp=s.road, air_temp=s.air)


# ---------------------------------------------------------------- Assetto Corsa Competizione and EVO

ACC = Table("""packet 0i  status 4i  session 8i  laps 132i  position 136i  now 140i  last 144i  best 148i  left 152f  in_box 160i  sector 164i
total 172i  tyre 176u*33  fraction 248f  cars 252i  places 256f*180  ids 976i*60  me 1216i  flag 1224i  penalty 1228i  in_pit 1236i  valid 1408i
rain 1560i  rain10 1564i  rain30 1568i""")
ACC_CAR = Table("throttle 4f  brake 8f  fuel 12f  speed 28f  temp 152f*4  heading 208f  damage 224f*5  air 288f  road 292f  wheels 420f*12")
ACC_STATIC = Table("car 68u*33  track 134u*33")
PARTS = ("front", "rear", "left side", "right side", "centre")


def kunos_others(places, count, me):
    """The other cars out of the row of places both games have. Empty seats are all zeros."""
    spots = ((i, places[3 * i:3 * i + 3]) for i in range(max(0, min(count, 60))) if i != me)
    return [(i, x, z, y) for i, (x, y, z) in spots if x or z]


class Competizione(Source):
    id, name = "acc", "Assetto Corsa Competizione"
    missing = ("wear", "gaps")
    prefix, program = "Local\\acpmf_", "ac2-win64-shipping"
    SESSIONS = {0: "practice", 1: "qualifying", 2: "race", 3: "time trial", 4: "time trial", 7: "practice", 8: "qualifying"}
    FLAGS = {1: "blue", 2: "yellow", 3: "black", 5: "chequered", 6: "penalty"}
    RAIN = ("dry", "light rain", "light rain", "heavy rain", "heavy rain", "storm")
    SERVE = {1: "drive-through", 7: "drive-through", 19: "drive-through", **dict.fromkeys((2, 3, 4, 8, 9, 10), "stop-go")}

    def read(self, now):
        if not running(self.program):                   # the first Assetto Corsa uses the same names for other data
            return None
        pages = [read_shared(self.prefix + name, table.size) for name, table in
                 (("graphics", ACC), ("physics", ACC_CAR), ("static", ACC_STATIC))]
        if not all(pages):
            return None
        g, p, st = (table.read(page) for table, page in zip((ACC, ACC_CAR, ACC_STATIC), pages))
        if g.status != 2:
            return None
        session = self.SESSIONS.get(g.session, "practice")
        race = session == "race"
        i = g.ids.index(g.me) if g.me in g.ids else None
        coming = next((minutes for level, minutes in ((g.rain10, 10), (g.rain30, 30)) if level >= 2), None) if g.rain == 0 else None
        return dict(
            stamp=g.packet, session=session, uid=(st.car, st.track, g.session), track=together(st.track).title(), car=st.car.replace("_", " "),
            lap=g.laps + 1, fraction=share(g.fraction), lap_ms=ms_or_none(g.now), last_lap_ms=ms_or_none(g.last), best_ms=0 if race else ms_or_none(g.best),
            speed=p.speed, throttle=p.throttle, brake=p.brake, place=(g.places[3 * i], g.places[3 * i + 2]) if i is not None else (None, None),
            up=g.places[3 * i + 1] if i is not None else 0.0, nose=(-math.sin(p.heading), math.cos(p.heading)) if i is not None else None,
            others=() if session == "time trial" else kunos_others(g.places, g.cars, i),
            sector=g.sector, position=g.position, cars=g.cars, in_pit=bool(g.in_box or g.in_pit), total_laps=g.total if race else 0,
            time_left_s=max(0.0, g.left / 1000) if g.left < 1e9 else 0.0, lap_invalid=not g.valid, fuel=p.fuel, tyre_temp=p.temp,
            tyre={"dry_compound": "dry tyres", "wet_compound": "wet tyres"}.get(g.tyre, g.tyre), flag=self.FLAGS.get(g.flag, ""), finished=g.flag == 5,
            to_serve=self.SERVE.get(g.penalty, ""), damage={n: round(d) for n, d in zip(PARTS, p.damage) if d >= 1},
            weather=self.RAIN[g.rain] if 0 <= g.rain < 6 else "", rain_in_min=coming, track_temp=p.road, air_temp=p.air)


EVO = Table("""packet 0i  status 4i  player 24Q*2  now 188i  fuel 196f  tyre 256s*33  temp0 232f  temp1 488f  temp2 744f  temp3 1000f  fraction 1244f
damage 1260f*5  laps 2384i  position 2388I  cars 2392I  last 2396i  best 2400i  flag 2404i  left 2524i  total 2544i  invalid 2849B  car 3086s*33
box 3119B  pit 3120B  places 3124f*180  ahead 3844f  behind 3848f  ids 3940Q*120""")
EVO_STATIC = Table("session 32i  track 136s*33  layout 169s*33  length 204f")


class Evo(Source):
    id, name = "evo", "Assetto Corsa EVO"
    missing = ("wear", "forecast")
    prefix = "Local\\acevo_pmf_"
    SESSIONS = {0: "time trial", 1: "race"}
    FLAGS = {4: "blue", 5: "yellow", 6: "black", 8: "chequered"}

    def read(self, now):
        pages = [read_shared(self.prefix + name, table.size) for name, table in
                 (("graphics", EVO), ("physics", ACC_CAR), ("static", EVO_STATIC))]
        if not all(pages):
            return None
        g, p, st = (table.read(page) for table, page in zip((EVO, ACC_CAR, EVO_STATIC), pages))
        if g.status != 2:
            return None
        session = self.SESSIONS.get(st.session, "practice")
        race = session == "race"
        ids = list(zip(g.ids[::2], g.ids[1::2]))
        i = ids.index(g.player) if any(g.player) and g.player in ids else None
        gap = lambda value: value if race and 0 < value < 600 else None
        w = p.wheels                                    # where the tyres touch the road: front left, front right, and so on
        right = w[3] - w[0], w[5] - w[2]
        nose = (right[1], -right[0]) if 1 < math.hypot(*right) < 3 else (-math.sin(p.heading), math.cos(p.heading))
        return dict(
            stamp=g.packet, session=session, uid=(g.car, st.track, st.layout, st.session), track=together(st.track, st.layout),
            car=g.car.replace("_", " "), lap=max(0, g.laps) + 1, fraction=share(g.fraction), lap_ms=ms_or_none(g.now), last_lap_ms=ms_or_none(g.last),
            best_ms=0 if race else ms_or_none(g.best), speed=p.speed, throttle=p.throttle, brake=p.brake,
            place=(g.places[3 * i], g.places[3 * i + 2]) if i is not None else (None, None), length=max(0.0, st.length),
            up=g.places[3 * i + 1] if i is not None else 0.0, nose=nose if i is not None else None,
            others=() if session == "time trial" else kunos_others(g.places, g.cars, i),
            position=g.position, cars=g.cars, in_pit=bool(g.box or g.pit), total_laps=max(0, g.total) if race else 0,
            time_left_s=max(0.0, g.left / 1000), lap_invalid=bool(g.invalid), fuel=g.fuel, tyre=g.tyre, tyre_temp=(g.temp0, g.temp1, g.temp2, g.temp3),
            flag=self.FLAGS.get(g.flag, ""), finished=g.flag == 8, damage={n: round(100 * share(d)) for n, d in zip(PARTS, g.damage) if d > 0.01},
            gap_ahead_s=gap(g.ahead), gap_behind_s=gap(g.behind), track_temp=p.road, air_temp=p.air)


# ---------------------------------------------------------------- iRacing, which describes its own data

class IRacing(Source):
    id, name = "iracing", "iRacing"
    missing = ("wear", "damage", "forecast")
    page = "Local\\IRSDKMemMapFileName"
    KINDS = {0: "c", 1: "?", 2: "i", 3: "I", 4: "f", 5: "d"}

    def __init__(self):
        super().__init__()
        self.known = self.over = None
        self.where, self.about = {}, {}

    def _describe(self, data, head):
        """Where every value is, and the text about the track and the drivers. Only when that changed."""
        self.where = {}
        for i in range(head[6]):
            kind, at, many, _, name = struct.unpack_from("<iii4s32s", data, head[7] + 144 * i)
            if kind in self.KINDS:
                self.where[name.split(b"\0")[0].decode("ascii", "replace")] = at, struct.Struct(f"<{many}{self.KINDS[kind]}")
        text = data[head[5]:head[5] + head[4]].split(b"\0")[0].decode("latin-1")
        one = lambda key: m[1].strip().strip('"') if (m := re.search(rf"^\s*{key}: *(.*)$", text, re.M)) else ""
        sessions, drivers = {}, {}
        for block in re.split(r"^\s*- (?=SessionNum:)", text, flags=re.M)[1:]:
            part = dict(re.findall(r"^\s*(\w+): *(.*?)\s*$", block, re.M))
            sessions[int(part["SessionNum"])] = part.get("SessionType", ""), part.get("SessionLaps", "")
        for block in re.split(r"^\s*- (?=CarIdx:)", text, flags=re.M)[1:]:
            part = dict(re.findall(r"^\s*(\w+): *(.*?)\s*$", block, re.M))
            if "UserName" in part:
                drivers[int(part["CarIdx"])] = part["UserName"].strip('"'), part.get("CarScreenName", "").strip('"')
        length = re.match(r"([\d.]+)", one("TrackLength"))
        config = one("TrackConfigName")
        self.about = {"track": together(one("TrackDisplayName"), config if config != "~" else ""), "sessions": sessions, "drivers": drivers,
                      "length": 1000 * float(length[1]) if length else 0.0}

    def read(self, now):
        start = read_shared(self.page, 112)
        if not start:
            return None
        head = struct.unpack_from("<10i", start)
        # version, status, tick rate, text version, text length, text at, values, values at, buffers, buffer length
        if not head[1] & 1 or not 0 < head[8] <= 4:
            return None
        tick, at = max(struct.unpack_from("<ii", start, 48 + 16 * i) for i in range(head[8]))
        data = read_shared(self.page, max(head[5] + head[4], head[7] + 144 * head[6], at + head[9]))
        if not data:
            return None
        if self.known != (head[3], head[6]):
            self._describe(data, head)
            self.known = head[3], head[6]

        def value(name, other=0):
            if name not in self.where:
                return other
            offset, form = self.where[name]
            got = form.unpack_from(data, at + offset)
            return got[0] if len(got) == 1 else got
        if not value("IsOnTrack") or value("IsReplayPlaying"):
            return None
        number, me = value("SessionNum"), value("PlayerCarIdx")
        kind, laps = self.about["sessions"].get(number, ("", ""))
        session = "race" if kind == "Race" else "qualifying" if "Qualify" in kind else "practice"
        race, flags, state = session == "race", value("SessionFlags"), value("SessionState")
        lap, position, left = max(1, value("Lap")), value("PlayerCarPosition"), value("SessionTimeRemain")
        places, behind = value("CarIdxPosition", ()), value("CarIdxF2Time", ())
        gaps, near = {}, {}
        for side in (-1, 1) if race and position and behind else ():
            if position + side > 0 and position + side in places:
                i = places.index(position + side)
                near[side] = {"name": self.about["drivers"].get(i, ("",))[0], "position": position + side,
                              "in_pit": bool((value("CarIdxOnPitRoad", ()) or {i: 0})[i])}
                gaps[side] = abs(behind[i] - behind[me]) or None
        # It only tells how far round everyone is, and on which side there's a car.
        length, around_lap, pits = self.about["length"], value("CarIdxLapDistPct", ()), value("CarIdxOnPitRoad", ())
        beside = {2: [-1], 3: [1], 4: [-1, 1], 5: [-1, -1], 6: [1, 1]}.get(value("CarLeftRight"), [])
        cars = [(i, ((at - value("LapDistPct") + 0.5) % 1 - 0.5) * length, at * length) for i, at in enumerate(around_lap)
                if i != me and at >= 0 and not (pits and pits[i])]
        cars = sorted((c for c in cars if abs(c[1]) < SIGHT), key=lambda c: abs(c[1]))
        sides = [3 * side * (1 + (n and side == beside[0])) for n, side in enumerate(beside)]      # the second on the same side is further out
        cars = tuple(Near(i, sides[n] if n < len(sides) and abs(ahead) < 8 else 0.0, ahead, at, 0.0) for n, (i, ahead, at) in enumerate(cars))
        # The race ends for the winner at the flag, and for everyone else at the end of the lap they're on.
        if not race or state < 5:
            self.over = None
        elif self.over is None:
            self.over = lap if position == 1 else lap + 1
        rain, total = value("Precipitation"), int(laps) if race and laps.isdigit() else 0
        return dict(
            spot=(value("LapDistPct") * length, 0.0), stamp=tick, session=session, uid=(self.about["track"], number, value("SessionUniqueID")), track=self.about["track"],
            car=self.about["drivers"].get(me, ("", ""))[1], lap=lap, fraction=share(value("LapDistPct")), lap_ms=ms(value("LapCurrentLapTime")),
            last_lap_ms=ms(value("LapLastLapTime")), best_ms=0 if race else ms(value("LapBestLapTime")), speed=value("Speed") * 3.6,
            throttle=value("Throttle"), brake=value("Brake"), length=self.about["length"], position=position, cars=sum(p > 0 for p in places),
            near=cars if length else None, clock=value("SessionTime"), in_pit=bool(value("OnPitRoad")), total_laps=total, time_left_s=left if 0 < left < 604_000 else 0.0,
            fuel=value("FuelLevel"), finished=lap >= (self.over or math.inf) or 0 < total < lap,
            flag="black" if flags & 0x10000 else "blue" if flags & 0x20 else "yellow" if flags & 0x108 else "",
            safety_car="safety car" if race and flags & 0xC000 else "", gap_ahead_s=gaps.get(-1), gap_behind_s=gaps.get(1),
            car_ahead=near.get(-1), car_behind=near.get(1), weather="heavy rain" if rain > 0.4 else "light rain" if rain > 0.02 else "dry",
            track_temp=value("TrackTempCrew") or value("TrackTemp"), air_temp=value("AirTemp"))


# ---------------------------------------------------------------- games that only say where you are, not how far round the lap

class Road:
    """Learns the way round on your first full lap, and tells how far along it you are after that."""

    def __init__(self):
        self.number = 0                                 # goes up with every new track
        self._forget()

    def _forget(self):
        self.lap, self.line, self.length = None, None, 0.0
        self.number += 1
        self._start(None)

    def _start(self, lap):
        self.whole = self.lap is not None and lap == self.lap + 1
        self.lap, self.trail, self.driven, self.near = lap, [], 0.0, 0

    def fraction(self, lap, x, y):
        if lap != self.lap:
            if self.line is None and self.whole and len(self.trail) > 100:
                self.line = np.array([*self.trail, (x, y)])
                self.along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(self.line, axis=0).T))])
                self.length = float(self.along[-1])
            self._start(lap)
        step = math.dist(self.trail[-1], (x, y)) if self.trail else 0.0
        if not self.trail or step >= 1:
            self.trail.append((x, y))
            self.driven += step
        if self.line is None:
            return min(0.9, self.driven / 8000)         # only good enough to tell that you're not at the line
        away = np.hypot(*(self.line - (x, y)).T)
        first = max(0, self.near - 60)
        best = first + int(np.argmin(away[first:self.near + 200]))      # stay close, the track can cross itself
        if away[best] > 40:
            best = int(np.argmin(away))
        if away[best] > 200:                            # this is somewhere else
            self._forget()
            self._start(lap)
            return 0.0
        self.near = best
        a, b = self.line[max(0, best - 1)], self.line[min(len(self.line) - 1, best + 1)]
        ahead = float(np.dot((x, y) - self.line[best], b - a) / (np.hypot(*(b - a)) or 1))
        at = share((self.along[best] + ahead) / self.length)
        if self.driven < self.length / 4 and at > 0.75:         # the start and the end of the lap are the same place
            return 0.0
        return 0.9999 if self.driven > self.length * 0.75 and at < 0.25 else min(0.9999, at)


FORZA = Table("on 0i  car 212i")
FORZA_DASH = Table("place 0f*3  speed 12f  temp 24f*4  fuel 44f  last 56f  now 60f  race 64f  lap 68H  position 70B  throttle 71B  brake 72B")


class Forza(Source):
    """Sends to the same port as F1. The Horizon games have 12 more bytes in the middle than the Motorsport ones."""
    id, name, measures = "forza", "Forza", False        # Road does that
    SIZES = {311: ("Forza Motorsport", 232), 331: ("Forza Motorsport", 232), 323: ("Forza Horizon", 244), 324: ("Forza Horizon", 244)}

    def __init__(self):
        super().__init__()
        self.data, self.heard = b"", -math.inf
        self.road, self.run, self.clock, self.new = Road(), 0, 0.0, None

    def takes(self, data):
        return len(data) in self.SIZES

    def feed(self, data):
        self.data, self.heard = data, time.monotonic()

    def read(self, now):
        if now - self.heard > 2:
            return None
        name, at = self.SIZES[len(self.data)]
        top, s = FORZA.read(self.data), FORZA_DASH.read(self.data, at)
        if not top.on or not s.position:                # in a menu, or just driving around
            return None
        if s.race < self.clock - 1 and s.race < 5:      # a new race, not a rewind
            self.run, self.new = self.run + 1, None
        self.clock = s.race
        around = self.road.fraction(s.lap, s.place[0], s.place[2])
        wear, ordinal, horizon = (0.0,) * 4, None, at == 244
        if len(self.data) == 331:
            *wear, ordinal = struct.unpack_from("<4fi", self.data, 311)
            self.new = round(wear[0]) if self.new is None else self.new
            wear = tuple(100 * abs(w - self.new) for w in wear)
        self.missing = ("gaps", "damage", "forecast", "radar", *(() if ordinal is not None else ("wear",)), *(("fuel",) if horizon else ()))
        return dict(
            game=name, session="race", uid=(top.car, self.run, self.road.number), track="" if ordinal is None else f"track {ordinal}", car=f"car {top.car}",
            lap=s.lap + 1, fraction=around, lap_ms=ms(s.now), last_lap_ms=ms(s.last), speed=s.speed * 3.6, throttle=s.throttle / 255,
            brake=s.brake / 255, place=(s.place[0], -s.place[2]), length=self.road.length, position=s.position, fuel=100 * s.fuel, fuel_unit="percent",
            wear=wear, tyre_temp=tuple((f - 32) * 5 / 9 for f in s.temp))


DIRT = Table("now 4f  dist 8f  x 16f  y 24f  speed 28f  throttle 116f  brake 124f  lap 144f  position 156f  laps 240f  length 244f  last 248f")


class Dirt(Source):
    """The older Codemasters games. Also to the F1 port."""
    id, name = "dirt", "DiRT or GRID"
    missing = ("wear", "gaps", "damage", "forecast", "fuel", "radar")

    def __init__(self):
        super().__init__()
        self.data, self.heard, self.run, self.clock, self.on = b"", -math.inf, 0, 0.0, 0

    def takes(self, data):
        return len(data) == 264

    def feed(self, data):
        self.data, self.heard = data, time.monotonic()

    def read(self, now):
        if now - self.heard > 2:
            return None
        s = DIRT.read(self.data)
        if s.length <= 0:
            return None
        lap = int(s.lap) + 1
        if lap < self.on or (lap == 1 and s.now < self.clock - 1):
            self.run += 1
        self.on, self.clock = lap, s.now
        total = int(s.laps)
        return dict(
            session="race", uid=(self.run, round(s.length)), lap=lap, fraction=share(s.dist / s.length), lap_ms=ms(s.now), last_lap_ms=ms(s.last),
            speed=s.speed * 3.6, throttle=s.throttle, brake=s.brake, place=(s.x, s.y), length=s.length, position=max(0, int(s.position)),
            total_laps=total if total > 1 else 0, finished=total > 1 and lap > total)


# ---------------------------------------------------------------- Gran Turismo 7, from a PlayStation on the same network

GT7 = Table("x 4f  y 12f  fuel 68f  tank 72f  speed 76f  temp 96f*4  id 112i  lap 116h  laps 118h  best 120i  last 124i  position 132h  cars 134h  "
            "flags 142H  throttle 145B  brake 146B  car 292i")
GT7_KEY = b"Simulator Interface Packet GT7 ver 0.0"[:32]


def salsa20(data, key, nonce):
    """The game scrambles its packets with this well-known cipher. The same call scrambles and unscrambles."""
    c, k, n = struct.unpack("<4I", b"expand 32-byte k"), struct.unpack("<8I", key), struct.unpack("<2I", nonce)
    turn = lambda v, by: ((v << by) | (v >> (32 - by))) & 0xFFFFFFFF
    rounds = [(0, 4, 8, 12), (5, 9, 13, 1), (10, 14, 2, 6), (15, 3, 7, 11), (0, 1, 2, 3), (5, 6, 7, 4), (10, 11, 8, 9), (15, 12, 13, 14)]
    out = bytearray()
    for block in range(math.ceil(len(data) / 64)):
        start = [c[0], *k[:4], c[1], *n, block, 0, c[2], *k[4:], c[3]]
        x = start[:]
        for _ in range(10):
            for a, b, d, e in rounds:
                x[b] ^= turn((x[a] + x[e]) & 0xFFFFFFFF, 7)
                x[d] ^= turn((x[b] + x[a]) & 0xFFFFFFFF, 9)
                x[e] ^= turn((x[d] + x[b]) & 0xFFFFFFFF, 13)
                x[a] ^= turn((x[e] + x[d]) & 0xFFFFFFFF, 18)
        stream = struct.pack("<16I", *((a + b) & 0xFFFFFFFF for a, b in zip(x, start)))
        out += bytes(a ^ b for a, b in zip(data[64 * block:], stream))
    return bytes(out)


def gt7_open(packet):
    """The readable packet, or None if it isn't one."""
    if len(packet) != 296:
        return None
    seed = struct.unpack_from("<I", packet, 0x40)[0]
    data = salsa20(packet, GT7_KEY, struct.pack("<II", seed ^ 0xDEADBEAF, seed))
    return data if data[:4] == b"0S7G" else None


class GranTurismo(Source):
    """Only listens on the network while the driver has chosen this game."""
    id, name, measures = "gt7", "Gran Turismo 7", False
    missing = ("wear", "gaps", "damage", "forecast", "radar")
    host, ask_port, port, console = "", 33739, 33740, "255.255.255.255"

    def __init__(self):
        super().__init__()
        self.sock, self.data = None, b""
        self.heard = self.asked = self.tried = -math.inf
        self.road, self.run, self.last_id, self.on, self.ran = Road(), 0, None, 0, 0.0

    def stop(self):
        if self.sock:
            self.sock.close()
        self.sock = self.problem = None

    def _listen(self, now):
        if not self.sock:
            if now - self.tried < 5:
                return
            self.tried = now
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind((self.host, self.port))
                sock.setblocking(False)
            except OSError:
                sock.close()
                self.problem = f"Another program is using port {self.port}, so I can't hear Gran Turismo 7."
                return
            self.sock, self.problem = sock, None
        if now - self.asked > 5:                        # the game stops after a few seconds without this
            self.asked = now
            try:
                self.sock.sendto(b"A", (self.console, self.ask_port))
            except OSError as e:
                print(f"[gt7] {e!r}")                   # no network right now
        newest = None
        for _ in range(300):
            try:
                newest = self.sock.recv(512)
            except BlockingIOError:
                break
            except OSError:
                continue
        if newest and (data := gt7_open(newest)):
            self.data, self.heard = data, now

    def read(self, now):
        self._listen(now)
        if not self.data or now - self.heard > 2:
            return None
        s = GT7.read(self.data)
        ticks, self.last_id = s.id - (self.last_id if self.last_id is not None else s.id), s.id
        if not s.flags & 1 or s.flags & 6 or s.lap < 1:         # not on track, paused or loading
            return None
        if s.lap != self.on:
            self.run += s.lap < self.on
            self.on, self.ran = s.lap, 0.0
        elif 0 < ticks < 60:
            self.ran += ticks / 60                      # the game doesn't send the time of this lap, but 60 packets a second
        around = self.road.fraction(s.lap, s.x, s.y)
        race = s.laps > 1 or s.cars > 1
        return dict(
            session="race" if race else "time trial", uid=(s.car, race, self.run, self.road.number), car=f"car {s.car}", lap=s.lap, fraction=around,
            lap_ms=round(1000 * self.ran), last_lap_ms=ms_or_none(s.last), best_ms=0 if race else ms_or_none(s.best), speed=s.speed * 3.6,
            throttle=s.throttle / 255, brake=s.brake / 255, place=(s.x, s.y), length=self.road.length, position=max(0, s.position), cars=max(0, s.cars),
            total_laps=max(0, s.laps) if race else 0, fuel=max(0.0, s.fuel), tyre_temp=s.temp, finished=race and 0 < s.laps < s.lap)


def sources():
    """All of them, in the order "auto" looks. Competizione comes before the first Assetto Corsa, see App.poll."""
    return [game() for game in (Competizione, Evo, RaceRoom, IRacing, LeMans, RFactor, Automobilista, Forza, Dirt, GranTurismo)]
