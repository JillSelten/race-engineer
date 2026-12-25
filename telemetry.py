"""Reads live telemetry from F1 24 / F1 25 (UDP) and Assetto Corsa (shared memory).

Both sources produce the same Snapshot, so the engineer doesn't care which game is running.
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
    flag: str = ""                    # yellow / blue / black / penalty / chequered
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
    # Practice, qualifying and time trial. Times are 0 while unknown.
    lap_type: str = ""                # out lap / in lap, empty for a normal lap
    best_ms: int = 0                  # your best lap this session
    record_ms: int = 0                # your personal best at this track (F1 time trial)
    rival_ms: int = 0                 # the rival you picked (F1 time trial)
    fastest_ms: int = 0               # the quickest lap of anyone (F1)
    next_ms: int = 0                  # the best lap of whoever is one place ahead (F1)
    last_safe: int = 0                # last place that gets through this part of qualifying (F1)
    car: str = ""                     # Assetto Corsa only, F1 cars are close enough to share a record
    news: tuple = ()                  # what race control said since the last snapshot (F1)


@dataclass
class Point:
    """One moment of a lap, for comparing laps. Both games send these."""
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
    y: float | None
    sector: int                       # 0, 1, 2

    @property
    def usable(self):
        return self.note in ("", "out lap", "in lap")       # those two are ruled out by their pit stop and lap time


@dataclass
class DriveSample(Point):
    """Adds what is needed to work out driving style (F1 only)."""
    steer: float                      # 0..1, either direction
    front_slip: float                 # average slip angle in degrees, either direction
    rear_slip: float
    front_ratio: float                # worst wheel slip ratio, spinning or locking
    rear_ratio: float
    setup: dict | None


# ---------------------------------------------------------------- F1 24 / F1 25

HEADER = struct.Struct("<HBBBBBQfIIBB")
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
TRACKS = {0: "Melbourne", 2: "Shanghai", 3: "Bahrain", 4: "Catalunya", 5: "Monaco", 6: "Montreal",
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
        self.names = {}
        self.bests = {}          # car -> its best lap in ms, for sessions where that decides the order
        self.news = deque(maxlen=20)
        self.lights_out = None   # when the race started, until you move

    def feed(self, data):
        if len(data) < HEADER.size:
            return
        head = HEADER.unpack_from(data)
        fmt, packet_id, uid, player = head[0], head[5], head[6], head[10]
        layout = FORMATS.get(fmt)
        if not layout:
            self.problem = f"F1 is sending UDP format {fmt}. Set it to 2024, 2025 or 2026 in the game."
            return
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
        self.packets[packet_id] = data[HEADER.size:]
        if packet_id == 4:
            start, length = layout["name"]
            for i in range(layout["cars"]):
                raw = data[HEADER.size + 1 + i * layout["part"] + start:][:length]
                self.names[i] = raw.split(b"\0")[0].decode("utf-8", "replace")
        elif packet_id == 3:
            self._event(data[HEADER.size:], head[7])
        elif packet_id == 11:                       # lap history, one car at a time
            car, best_lap = data[HEADER.size], data[HEADER.size + 3]
            self.bests[car] = struct.unpack_from("<I", data, HEADER.size + 7 + 14 * (best_lap - 1))[0] \
                if 1 <= best_lap <= 100 else 0
        elif packet_id == 6 and all(k in self.packets for k in (1, 2, 7, 13)):
            self.samples.append(self._sample(head[7]))

    def _event(self, p, t):
        """Race control. Every event is (kind, ...), see Engineer._news."""
        code, car = p[:4], p[4]
        who = (self.names.get(car, ""), car == self.player)
        if code == b"FTLP":
            self.news.append(("fastest lap", *who, round(1000 * struct.unpack_from("<f", p, 5)[0])))
        elif code == b"RTMT" and (self.fmt == 2024 or p[5] not in (2, 5, 9, 10)):      # those just finished or skipped it
            self.news.append(("out", *who))
        elif code == b"RDFL":
            self.news.append(("red flag",))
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
        x, _, y = struct.unpack_from("<3f", p[0], me * self.layout["motion"]) if 0 in p else (None,) * 3
        session = _session_name(s[5])
        note = "pit stop" if lap[15] else "safety car" if p[1][124] else "not valid" if lap[18] \
            else _lap_type(session, lap[25])
        return DriveSample(
            game="F1", uid=self._run(s[5], s[6]), t=t, lap=lap[14], fraction=lap[10] / s[4] if s[4] else 0.0,
            lap_ms=lap[1], last_lap_ms=lap[0], note=note, track=TRACKS.get(s[6], "unknown"), length=s[4],
            session=session, position=lap[13], tyre=COMPOUNDS.get(status[14], "unknown"),
            speed=speed, throttle=throttle, brake=brake, x=x, y=y, sector=lap[17], steer=abs(steer),
            front_slip=mean(angle[2], angle[3]), rear_slip=mean(angle[0], angle[1]),
            front_ratio=max(abs(ratio[2]), abs(ratio[3])), rear_ratio=max(abs(ratio[0]), abs(ratio[1])), setup=setup)

    def _rival(self, laps, i):
        status = STATUS.unpack_from(self.packets[7], i * self.layout["status"])
        return {"name": self.names.get(i) or "unknown", "position": laps[i][13],
                "last_lap_ms": laps[i][0], "tyre": COMPOUNDS.get(status[14], "unknown"),
                "tyre_age_laps": status[15], "pit_stops": laps[i][16]}

    def snapshot(self):
        p = self.packets
        if not all(k in p for k in (1, 2, 6, 7, 10)):
            return None
        lay, me = self.layout, self.player
        s = p[1]
        weather, track_t, air_t, total_laps, length, kind, track, _, time_left, _ = SESSION.unpack_from(s)
        if s[15]:                                   # game paused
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
        gap = lambda l: (l[6] / 1000 + l[7] * 60) or None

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
        overtake = False
        if 16 in p:                                 # 2026 rules: overtake mode replaces DRS
            aero = p[16][me * 10: me * 10 + 10]
            overtake = bool(aero[4])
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
            flag={2: "blue", 3: "yellow"}.get(status[16], ""),
            safety_car={1: "safety car", 2: "virtual safety car"}.get(s[124], ""),
            finished=lap[26] == 3, penalties_s=lap[19], warnings=lap[21],
            damage={n: v for n, v in zip(DAMAGE_PARTS, parts) if v},
            gap_ahead_s=gap(lap) if race and ahead is not None else None,
            gap_behind_s=gap(laps[behind]) if race and behind is not None else None,
            car_ahead=self._rival(laps, ahead) if race and ahead is not None else None,
            car_behind=self._rival(laps, behind) if race and behind is not None else None,
            lap_type=_lap_type(session, lap[25]),
            best_ms=self._trial(0) if kind == 18 else 0 if race else self.bests.get(me, 0),
            record_ms=self._trial(1) if kind == 18 else 0, rival_ms=self._trial(2) if kind == 18 else 0,
            fastest_ms=min((ms for ms in self.bests.values() if ms), default=0) if session == "qualifying" else 0,
            next_ms=self.bests.get(place.get(lap[13] - 1), 0) if session == "qualifying" else 0,
            last_safe=_last_safe(kind, len(place)), news=news,
            weather=WEATHER[weather] if weather < len(WEATHER) else "unknown", rain_in_min=rain,
            track_temp=track_t, air_temp=air_t, ers_percent=round(100 * ers / ERS_MAX_J),
            pit_window=(s[653], s[654]) if s[653] else None, pit_rejoin=s[655] if s[653] else 0, overtake_ready=overtake)


class F1Source:
    def __init__(self, host="127.0.0.1", port=20777):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.sock.bind((host, port))
        self.sock.setblocking(False)
        self.decoder = F1Decoder()
        self.last_seen = 0.0

    def poll(self):
        while True:
            try:
                data = self.sock.recv(4096)
            except BlockingIOError:
                break
            except ConnectionResetError:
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


def _read_shared(name, kind):
    """Copy a struct out of shared memory. Opens an existing block only, never creates one."""
    handle = _k32.OpenFileMappingW(4, False, name)
    if not handle:
        return None
    try:
        view = _k32.MapViewOfFile(handle, 4, 0, 0, ctypes.sizeof(kind))
        if not view:
            return None
        try:
            return kind.from_buffer_copy(ctypes.string_at(view, ctypes.sizeof(kind)))
        finally:
            _k32.UnmapViewOfFile(view)
    finally:
        _k32.CloseHandle(handle)


class ACSource:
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
            track_temp=p.roadTemp, air_temp=p.airTemp, car=st.carModel)
