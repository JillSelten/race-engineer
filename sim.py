"""Builds fake F1 packets, for the demo and the tests."""
import math
import socket
import struct
import time

import numpy as np

from telemetry import FORMATS, HEADER, LAP, SESSION, SETUP, SETUP_FIELDS, STATUS

CAR_SETUP = dict(zip(SETUP_FIELDS, (25, 20, 60, 45, -3.0, -1.5, 0.02, 0.15, 30, 12, 9, 6, 22, 45, 97, 56, 40,
                                    20.5, 20.5, 23.5, 23.5)))


def packets(fmt=2026, uid=1, lap=1, fraction=0.0, total_laps=8, position=5, fuel=20.0, wear=5.0, last_ms=0,
            gap_ahead_ms=1800, gap_behind_ms=2500, weather=0, rain_in=None, safety_car=0, wing=0, pit=0,
            finished=False, session=15, player=3, temp=95, penalties=0, t=0.0, speed=200, throttle=0.0, brake=0.0,
            steer=0.0, front_slip=0.0, rear_slip=0.0, front_ratio=0.0, rear_ratio=0.0, setup=None, now_ms=0, x=0.0, y=0.0,
            status=1, invalid=False, time_left=3600, bests=None, trial=None, event=None,
            window=(0, 0, 0), stops=0, stop_ms=0, serve=(0, 0), nose=(0.0, -1.0), near=None, names=(), numbers=(), apart=(), drs=0,
            ers=2_000_000.0, cars=None, flag=0):
    """status: 1 flying lap, 2 in lap, 3 out lap. bests: {position: best lap in ms}. trial: (session, personal, rival) in ms.
    event: (code, bytes that follow it).
    window: (ideal lap, latest lap, place you'd come out in). serve: drive-throughs and stop-gos still to do.
    nose: which way everyone points, seen from above. near: {car: (x, y)} of the others.
    flag: 1 green, 2 blue, 3 yellow. apart: metres to the car ahead and to the one behind. cars: {car: {"age": of its tyres in laps, "drs": 1, "pit": 1}} of the others."""
    lay = FORMATS[fmt]
    n, sizes = lay["cars"], lay["sizes"]
    head = lambda pid: HEADER.pack(fmt, fmt % 100, 1, 0, 1, pid, uid, t, 0, 0, player, 255)
    size = lambda pid: sizes[pid] - HEADER.size

    s = bytearray(size(1))
    SESSION.pack_into(s, 0, weather, 30, 22, total_laps, 5000, session, 11, 0, int(time_left), 7200)
    s[124] = safety_car
    s[653:656] = bytes(window)
    if rain_in is not None:
        s[126] = 1
        s[127:135] = bytes([session, rain_in, 3, 25, 0, 20, 0, 80])

    # Player is car `player`, the others fill the remaining positions in order.
    others = iter(i for i in range(n) if i != player)
    order = {pos: player if pos == position else next(others) for pos in range(1, 21)}
    laps, state, telem, damage, setups, motion = (bytearray(size(i)) for i in (2, 7, 6, 10, 5, 13))
    place = bytearray(size(0))
    for car, (car_x, car_y) in {**(near or {}), player: (x, y)}.items():
        struct.pack_into("<6f3h", place, car * lay["motion"], car_x, 0.0, car_y, 0.0, 0.0, 0.0,
                         *(round(32767 * n / math.hypot(*nose)) for n in (nose[0], 0.0, nose[1])))
    for pos, car in order.items():
        me, other = car == player, (cars or {}).get(car, {})
        gap = gap_ahead_ms if me else gap_behind_ms if pos == position + 1 else 3000
        small = [pos, lap, pit if me else other.get("pit", 0), stops if me else 0, min(2, max(0, int(fraction * 3))), int(me and invalid),
                 penalties if me else 0, 0, 0, *(serve if me else (0, 0)), pos, status if me else 1,
                 3 if me and finished else 2, 0]
        total = (lap - 1 + fraction) * 5000 + (0 if me else apart[0] if pos == position - 1 else -apart[1] if pos == position + 1 else 2000) \
            if apart else 0.0
        LAP.pack_into(laps, car * LAP.size, last_ms, int(now_ms), 0, 0, 0, 0, 0 if pos == 1 else gap, 0, 0, 0,
                      fraction * 5000, total, 0.0, *small, 0, stop_ms if me else 0, 0, 0.0, 0)
        STATUS.pack_into(state, car * lay["status"], 0, 0, 1, 55, 0, fuel, 110.0, 0.0, 13000, 4000, 8, drs if me else other.get("drs", 0), 0,
                         18, 17, other.get("age", 4), flag if me else 0)
        struct.pack_into("<f", state, car * lay["status"] + 37, ers)
        telem[car * lay["telem"] + 34: car * lay["telem"] + 38] = bytes([temp - 5, temp - 5, temp, temp])
        # rear-left, rear-right, front-left, front-right
        struct.pack_into("<4f", damage, car * lay["damage"], wear - 2, wear - 2, wear, wear - 1)
        damage[car * lay["damage"] + lay["wings"]] = wing if me else 0
    struct.pack_into("<Hfff", telem, player * lay["telem"], int(speed), throttle, steer, brake)
    SETUP.pack_into(setups, player * SETUP.size, *(setup or CAR_SETUP).values(), 6, 50.0)
    front, rear = math.radians(front_slip), math.radians(rear_slip)
    struct.pack_into("<8f", motion, 64, rear_ratio, rear_ratio, front_ratio, front_ratio, -rear, -rear, -front, -front)
    people = bytearray(size(4))
    people[0] = 20
    for car in range(n):
        at = 1 + car * lay["part"] + lay["name"][0]
        name = (names[car] if car < len(names) else f"DRIVER{car}").encode()
        people[at: at + len(name)] = name
        people[at - 2] = numbers[car] if car < len(numbers) else 0
    out = [head(i) + bytes(b) for i, b in ((0, place), (1, s), (2, laps), (4, people), (5, setups), (7, state), (10, damage),
                                           (13, motion), (6, telem))]
    if event:
        out.append(head(3) + (event[0] + event[1]).ljust(size(3), b"\0"))
    for pos, ms in (bests or {}).items():               # the game sends these one car at a time
        history = bytearray(size(11))
        history[0], history[1], history[3] = order[pos], lap, 1 if ms else 0
        struct.pack_into("<I", history, 7, ms)
        out.append(head(11) + bytes(history))
    if trial:
        times, one = bytearray(size(14)), size(14) // 3
        for i, ms in enumerate(trial):
            struct.pack_into("<I", times, (i + 1) * one - 22, ms)
            times[(i + 1) * one - 1] = 1 if ms else 0
        out.append(head(14) + bytes(times))
    if 16 in sizes:
        out.append(head(16) + bytes(size(16)))
    return out


def driving(fraction, corners=10, understeer=2.5, spin=0.2, lock=0.0):
    """What a driver does at this point of an imaginary lap: straight, brake, corner, accelerate out."""
    x = fraction * corners % 1
    if x < 0.4:
        return dict(speed=280, throttle=1.0)
    if x < 0.55:
        return dict(speed=200, brake=0.9, steer=0.3 if x > 0.48 else 0.0, front_slip=4, rear_slip=3.5,
                    front_ratio=lock)
    if x < 0.75:
        return dict(speed=130, throttle=0.0 if x < 0.65 else 0.2, steer=-0.5, front_slip=3.5 + understeer,
                    rear_slip=3.5)
    return dict(speed=180, throttle=min(1.0, 0.3 + (x - 0.75) * 4), steer=0.2, front_slip=4, rear_slip=3.5,
                rear_ratio=spin if x < 0.9 else 0.02)


CORNERS = [(0.10, 85, 95), (0.16, 120, -60), (0.30, 190, 50), (0.42, 105, 85), (0.52, 150, -70), (0.61, 95, 110),
           (0.76, 210, 45), (0.90, 110, 105)]      # where on the lap, slowest speed in km/h, how far it turns in degrees


def make_lap(mistakes=None, length=5000, steps=500):
    """A believable lap of an imaginary track. Mistakes: {corner number: (km/h slower, m braked early, m late on power)}"""
    ds, limit = length / steps, np.full(steps + 1, 92.0)
    corner_steps = [round(c[0] * steps) for c in CORNERS]
    for number, (at, (_, slowest, _)) in enumerate(zip(corner_steps, CORNERS), 1):
        slower, early, late = (mistakes or {}).get(number, (0, 0, 0))
        limit[at - 2 - round(early / ds): at + 3 + round(late / ds)] = (slowest - slower) / 3.6
    v = limit.copy()
    for _ in range(2):                                  # twice, so the end of the lap joins the start
        v[-1] = min(v[-1], v[0])
        for i in range(steps - 1, -1, -1):
            v[i] = min(v[i], math.sqrt(v[i + 1] ** 2 + 2 * 40 * ds))
        v[0] = min(v[0], v[-1])
        for i in range(steps):
            v[i + 1] = min(v[i + 1], math.sqrt(v[i] ** 2 + 2 * (14 * (1 - (v[i] / 95) ** 2) + 0.2) * ds))
    change = np.diff(v, append=v[-1])
    turn, slide = np.zeros(steps + 1), np.zeros(steps + 1)
    grid = np.arange(steps + 1)
    heading = np.zeros(steps + 1)
    for at, (_, _, angle) in zip(corner_steps, CORNERS):
        turn[at - 6: at + 9] = 0.45
        slide[at + 3: at + 9] = 0.2
        heading += math.radians(angle) / (1 + np.exp(-(grid - at) / 3.0))
    x, y = np.cumsum(np.cos(heading)) * ds, np.cumsum(np.sin(heading)) * ds
    drift = grid / steps
    return {"grid": grid / steps, "t": np.concatenate([[0], np.cumsum(ds / ((v[1:] + v[:-1]) / 2))]) * 1000,
            "speed": v * 3.6, "brake": np.where(change < -0.3, 0.9, 0.0),
            "throttle": np.where((change > 0.01) | (v > 90), 1.0, np.where(change < -0.3, 0.0, 0.3)),
            "steer": turn, "rear_ratio": slide, "x": x - drift * (x[-1] - x[0]), "y": y - drift * (y[-1] - y[0])}


def _nose(lap, fraction):
    return tuple(float(np.interp(fraction, lap["grid"], np.gradient(lap[k]))) for k in ("x", "y"))


def on_track(lap, ms, ahead, right):
    """(x, y) of a car this many seconds in front of you, and this many metres to the right of the line you drive."""
    fraction = float(np.interp((ms + 1000 * ahead) % lap["t"][-1], lap["t"], lap["grid"]))
    x, y = (float(np.interp(fraction, lap["grid"], lap[k])) for k in ("x", "y"))
    dx, dy = _nose(lap, fraction)
    return x - right * dy / math.hypot(dx, dy), y + right * dx / math.hypot(dx, dy)


def at_time(lap, ms):
    """What the car is doing this far into the lap, ready to hand to packets()."""
    fraction = float(np.interp(ms, lap["t"], lap["grid"]))
    now = {k: float(np.interp(fraction, lap["grid"], lap[k]))
           for k in ("speed", "brake", "throttle", "steer", "rear_ratio", "x", "y")}
    now["nose"] = _nose(lap, fraction)
    turning = now["steer"] > 0.1
    return dict(fraction=fraction, now_ms=ms, front_slip=6.0 if turning else 1.0, rear_slip=3.5 if turning else 1.0, **now)


DEMO_LAPS = [{1: (15, 0, 40), 4: (10, 20, 0)}, {4: (12, 30, 0), 6: (0, 0, 30)}, {4: (10, 20, 0), 8: (5, 0, 20)},
             {4: (14, 30, 0), 6: (8, 0, 30)}, {1: (30, 60, 60), 6: (30, 60, 60)}, {2: (6, 0, 0), 4: (8, 20, 0)},
             {7: (12, 20, 0)}, {4: (12, 30, 0), 6: (0, 0, 20)}]


NAMES = ("RIVERA", "BECKER", "OKAFOR", "YOU", "xX_F4stTurtle_Xx", "MORETTI", "TANAKA", "DUBOIS", "KOWALSKI", "HUGHES", "SILVA", "NOVAK",
         "PETROV", "JANSEN", "ROSSI", "WALSH", "SUZUKI", "FISCHER", "COSTA", "LARSEN")
# Two rivals. When in the race, how many seconds in front of you and how many metres to your right: you pass the first one, who comes
# back fast on the left but doesn't make it. You pass the second one after your stop.
FIGHTS = {4: ((0, 1.0, 1.3, 1.4, 1.48, 1.6, 2.2, 2.34, 2.46, 2.6, 5.96, 6.04, 8),
              (1.8, 1.0, 0.45, 0.08, -0.35, -0.9, -1.9, -0.05, -0.03, -0.9, -0.7, 2.5, 2.8),
              (0, 0, 0, 3, 3, 0, 0, -3, -3, 0, 0, 0, 0)),
          5: ((0, 5.96, 6.04, 6.3, 6.4, 6.55, 6.8, 8), (-1.6, -2.5, 1.4, 0.45, 0.08, -0.3, -0.9, -1.2), (0, 0, 0, 0, 3.2, 3.2, 0, 0))}


def demo_gaps(t):
    """Milliseconds to the car ahead and the one behind at this moment of the demo race. You're catching the third one all the time."""
    first, second = (float(np.interp(t, when, ahead)) for when, ahead, _ in FIGHTS.values())
    ahead = first if t < 1.5 else second if 6 < t < 6.6 else max(1.5, 5.0 - 0.7 * t)
    behind = -second if t < 1.5 or t > 6.6 else 3.0 if t > 6 else -first
    return {"gap_ahead_ms": int(1000 * max(0.05, ahead)), "gap_behind_ms": int(1000 * max(0.05, behind))}


def run_race(port, stop, lap_seconds=8.0):
    """An eventful eight-lap race at high speed, sent over UDP like the real game."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    laps, count = [make_lap(m) for m in DEMO_LAPS], len(DEMO_LAPS)
    times = [int(l["t"][-1]) for l in laps]
    start, uid = time.monotonic(), time.time_ns()
    news = [(3.3, b"FTLP", struct.pack("<Bf", 7, min(times[:3]) / 1000 - 0.2)), (4.6, b"SCAR", bytes([1, 1])), (4.8, b"SCAR", bytes([1, 3])),
            (5.6, b"RTMT", bytes([1, 8]))]
    while not stop.is_set():
        t = (time.monotonic() - start) / lap_seconds
        done = min(int(t), count)
        lap = laps[min(done, count - 1)]
        ms = (t % 1 if t < count else 1.0) * lap["t"][-1]
        stopped = t > 6
        state = dict(uid=uid, lap=min(done + 1, count), total_laps=count, fuel=max(0.0, 15.5 - 2 * t),
                     wear=8 + 9 * t if t < 5.99 else 3 + 9 * (t - 6),
                     last_ms=times[done - 1] if done else 0, position=5 if t < 1.5 else 4 if not stopped else 6 if t < 6.6 else 5,
                     window=(6, 7, 6), pit=1 if 5.95 < t < 6.05 else 0, stops=int(stopped), stop_ms=2400 if 5.98 < t < 6.05 else 0,
                     cars={2: {"age": 9}}, **demo_gaps(t), rain_in=10 if t > 5.4 else None,
                     safety_car=1 if 4.2 < t < 4.7 else 0, flag=3 if 3.38 < t < 3.55 else 0, wing=25 if t > 3.6 else 0, finished=t >= count,
                     t=(sum(times[:done]) + ms) / 1000, **at_time(lap, ms))
        event = news.pop(0)[1:] if news and t > news[0][0] else None
        near = {car: on_track(lap, ms, np.interp(t, when, ahead), np.interp(t, when, right)) for car, (when, ahead, right) in FIGHTS.items()}
        for packet in packets(event=event, near=near, names=NAMES, **state):
            sock.sendto(packet, ("127.0.0.1", port))
        if t > count + 0.5:
            return
        time.sleep(0.02)


# Out of the pits, two quick laps, one that doesn't count, and a last one as the clock runs out.
QUALIFYING_LAPS = [{}, {1: (15, 0, 40), 4: (14, 30, 0), 6: (8, 0, 30)}, {4: (10, 20, 0), 8: (5, 0, 20)},
                   {2: (0, 30, 0), 6: (0, 0, 30)}, {7: (3, 0, 0)}]


def grid_order(mine, leader):
    """(my position, {position: best lap}) with 19 rivals, 60 ms apart. mine is my best lap, or 0 without one."""
    rivals = [leader + 60 * i for i in range(19)]
    place = 1 + sum(r <= mine for r in rivals) if mine else 20
    return place, dict(enumerate(rivals[:place - 1] + [mine] + rivals[place - 1:], 1))


def run_qualifying(port, stop, lap_seconds=13.0):
    """The first part of qualifying, sent over UDP like the real game."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    laps, count = [make_lap(m) for m in QUALIFYING_LAPS], len(QUALIFYING_LAPS)
    times = [int(l["t"][-1]) for l in laps]
    counted = [0, times[1], times[2], 0, times[4]]
    start, uid, leader = time.monotonic(), time.time_ns(), min(times[1:]) - 150
    while not stop.is_set():
        t = (time.monotonic() - start) / lap_seconds
        done = min(int(t), count)
        now = min(done, count - 1)
        ms = (t % 1 if t < count else 1.0) * laps[now]["t"][-1]
        place, bests = grid_order(min((c for c in counted[:done] if c), default=0), leader)
        state = dict(uid=uid, session=5, lap=done + 1, fuel=max(1.0, 12 - 1.6 * t), wear=2 + 3 * t,
                     last_ms=times[done - 1] if done else 0, position=place, bests=bests,
                     pit=1 if t < 0.06 else 0, status=3 if t < 1 else 1, invalid=3.4 < t < 4, finished=t >= count,
                     time_left=max(0.0, (count - 0.6 - t) * 80), t=(sum(times[:done]) + ms) / 1000, **at_time(laps[now], ms))
        if t >= count:                                  # over the line for the last time
            state.update(at_time(laps[now], 60 + 1000 * (t - count)))
        for packet in packets(**state):
            sock.sendto(packet, ("127.0.0.1", port))
        if t > count + 0.4:
            return
        time.sleep(0.02)
