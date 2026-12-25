"""Records every lap and works out where time was lost and gained, corner by corner.

Each lap is stored on the same 500 steps around the track, so two laps can be compared at the same place.
"""
import json
import re
from collections import Counter
from datetime import datetime
from itertools import dropwhile
from statistics import mean, median

import numpy as np

STEPS = 500
GRID = np.linspace(0, 1, STEPS + 1)
CORNER_DIP = 15         # km/h the speed must drop and recover to count as a corner
WORTH_IT = 0.02         # seconds, smaller differences are noise
KEEP_SESSIONS = 50


def find_corners(speed):
    """Slowest points of a lap, and the borders between the stretches that belong to them."""
    v = np.convolve(np.pad(speed, 3, mode="edge"), np.ones(7) / 7, mode="valid")
    lows, highs, rising = [], [], False
    top = low = 0
    for i in range(len(v)):
        if rising:
            if v[i] >= v[top]:
                top = i
            elif v[top] - v[i] > CORNER_DIP:
                highs.append(top)
                rising, low = False, i
        elif v[i] < v[low]:
            low = i
        elif v[i] - v[low] > CORNER_DIP:
            if v[max(0, low - 1)] > v[low] or low > 0:      # not just the run up from the start line
                lows.append(low)
            rising, top = True, i
    if not rising and lows and len(v) - 1 - low > 0 and v[highs[-1] if highs else 0] - v[low] > CORNER_DIP:
        lows.append(low)
    # A corner owns its braking and most of the run after it, where a good exit pays off.
    borders = [0]
    for a, b in zip(lows, lows[1:]):
        peak = a + int(np.argmax(v[a:b + 1]))
        borders.append(int(a + 0.7 * (peak - a)))
    return lows, borders + [STEPS]


class Lap:
    """One stored lap as arrays, with what the driver did in each corner."""

    def __init__(self, data):
        self.data = data
        self.t, self.v, self.throttle, self.brake = (np.array(data[k], float) for k in ("t", "v", "th", "br"))

    def corner(self, start, low, end, metres):
        """(seconds, brake point, slowest speed, full throttle point, speed on arrival). Points are in metres."""
        braking = np.nonzero(self.brake[start:low + 1] > 10)[0]
        power = np.nonzero(self.throttle[low:end + 1] > 95)[0]
        return ((self.t[end] - self.t[start]) / 1000,
                (start + braking[0]) * metres if len(braking) else None,
                float(self.v[max(start, low - 8):low + 9].min()),
                (low + power[0]) * metres if len(power) else None, float(self.v[start]))


def split(data, lows, borders, metres):
    """Lap.corner for every corner of a stored lap."""
    lap = Lap(data)
    return [lap.corner(a, low, b, metres) for a, low, b in zip(borders, lows, borders[1:])]


def good_laps(laps):
    """Laps that say something about pace: no pit stops, safety cars, spins or slow laps."""
    good = [l for l in laps if not l["note"]]
    quickest = min((l["ms"] for l in good), default=0)
    return [l for l in good if l["ms"] < quickest * 1.07]


def explain(lost, mine, best, mph):
    """Say in words why one corner was slower or faster than the other lap. Empty if nothing stands out."""
    gap = lambda i: mine[i] - best[i] if mine[i] is not None and best[i] is not None else 0
    brake, speed, power, arrival = gap(1), gap(2), gap(3), gap(4)       # minus = earlier, slower, sooner, slower
    step = lambda metres: f"{5 * round(abs(metres) / 5)} m"
    pace = lambda kmh: f"{abs(kmh) * (0.621 if mph else 1):.0f} {'mph' if mph else 'km/h'}"
    said = []
    if lost:
        if brake > 10 and (speed < -3 or power > 10):
            said.append(f"braked {step(brake)} too late")
        elif brake < -10:
            said.append(f"braked {step(brake)} earlier")
        if speed < -3:
            said.append(f"{pace(speed)} slower in the middle")
        if power > 10:
            said.append(f"on full throttle {step(power)} later")
        if not said and arrival < -5:
            said.append("still slow from the corner before")
    else:
        if brake > 10:
            said.append(f"braked {step(brake)} later")
        if speed > 3:
            said.append(f"carried {pace(speed)} more")
        if power < -10:
            said.append(f"on full throttle {step(power)} sooner")
    text = ", ".join(said[:2])
    return text[:1].upper() + text[1:]


def review(session, choice="race", mph=False):
    """Compare one lap, or the whole session on average, with the best lap."""
    laps = session["laps"]
    good = good_laps(laps)
    out = {"id": session["id"], "title": title(session), "choice": choice, "map": session["map"],
           "laps": [{k: l[k] for k in ("lap", "ms", "note", "position", "tyre")} for l in laps],
           "best": None, "sections": [], "speed": None}
    if not good:
        return out
    best = min(good, key=lambda l: l["ms"])
    out["best"] = {"lap": best["lap"], "ms": best["ms"]}
    out["typical_ms"] = round(median(l["ms"] for l in good))
    if session["kind"] == "race" and laps[-1]["position"] and session["start_position"]:
        out["positions"] = [session["start_position"], laps[-1]["position"]]

    picked = [l for l in laps if str(l["lap"]) == str(choice)]
    if picked and picked[0] is not best:
        mine, other = picked, [best]
        out["against"] = f"your best lap, lap {best['lap']}"
    elif picked:                                        # the best lap itself: show where it was special
        mine, other = picked, [l for l in good if l is not best]
        out["against"] = "your other laps"
    else:
        out["choice"] = "race"
        mine, other = [l for l in good if l is not best], [best]
        out["against"] = f"your best lap, lap {best['lap']}"

    metres = (session["length"] or 5000) / STEPS
    ref = Lap(best)
    lows, borders = find_corners(ref.v)
    if not lows:
        return out
    every = {l["lap"]: split(l, lows, borders, metres) for l in good + [l for l in mine if l not in good]}
    out["ideal_ms"] = round(1000 * sum(min(every[l["lap"]][i][0] for l in good) for i in range(len(lows))))
    if not mine or not other:
        return out

    def typical(rows):
        """Middle value of everything, so one odd lap doesn't bend the explanation."""
        return [median(values) if (values := [r[k] for r in rows if r[k] is not None]) else None for k in range(5)]

    for i, low in enumerate(lows):
        ours, theirs = [every[l["lap"]][i] for l in mine], [every[l["lap"]][i] for l in other]
        base = mean(r[0] for r in theirs)
        delta = round(mean(r[0] for r in ours) - base, 3)
        why = often = ""
        if abs(delta) >= WORTH_IT:
            # Explain it with the laps where it happened. An average over good and bad laps shows neither.
            did = [r for r in ours if (r[0] - base if delta > 0 else base - r[0]) >= abs(delta) / 2]
            why = explain(delta > 0, typical(did), typical(theirs), mph)
            often = f"{len(did)} of {len(ours)} laps" if len(did) < len(ours) else ""
        out["sections"].append({"corner": i + 1, "from": borders[i], "at": low, "to": borders[i + 1], "delta": delta,
                                "why": why, "often": often})
    average = lambda group, key: [round(float(x), 1) for x in np.mean([l[key] for l in group], axis=0)]
    out["speed"] = {"mine": average(mine, "v"), "other": average(other, "v"), "metres": metres,
                    "delta": [round((a - b) / 1000, 3) for a, b in zip(average(mine, "t"), average(other, "t"))]}
    return out


def title(session):
    when = datetime.fromisoformat(session["started"])
    name = f"{(session['track'] or session['game']).replace('_', ' ')}, {session['kind']}"
    return (f"Demo {session['kind']}" if session.get("demo") else name) + f", {when.day} {when:%b %H:%M}"


def brief(session, mph=False):
    """One or two spoken sentences about where the time goes."""
    if not session or len([l for l in session["laps"] if not l["note"]]) < 2:
        return "I need a couple of clean laps before I can compare corners."
    lost = sorted((s for s in review(session, mph=mph)["sections"] if s["delta"] >= WORTH_IT), key=lambda s: -s["delta"])
    if not lost:
        return "You're very consistent. No corner stands out."
    text = f"You lose the most in corner {lost[0]['corner']}, {lost[0]['delta']:.1f} seconds a lap." \
        if lost[0]["delta"] >= 0.1 else f"You lose a little in corner {lost[0]['corner']}."
    why = lost[0]["why"]
    return text if not why else f"{text} Compared with your best lap: {why[0].lower() + why[1:]}."


class Recorder:
    """Collects laps from any game. With a folder it saves them, without one it only remembers."""

    def __init__(self, folder=None, demo=False):
        self.folder, self.demo = folder, demo
        self.session = None
        self.prev = self.pending = None
        self.points, self.whole = [], False
        self.extra = 0                                  # added to the game's lap numbers in time trial

    def feed(self, p):
        """Take one Point. Returns True when a lap was added."""
        q = self.prev
        if q is None or p.uid != q.uid:
            self.extra = 0
        elif p.session == "time trial":                 # started over: go on from the lap that was thrown away
            self.extra = max(self.extra, q.lap - p.lap)
        p.lap += self.extra
        if q is None or p.uid != q.uid or (p.lap < q.lap and p.game != "F1"):
            self._new_session(p)
        elif p.lap < q.lap:                             # F1 flashback over the line: that lap didn't happen
            self.session["laps"] = [l for l in self.session["laps"] if l["lap"] < p.lap]
            self.points, self.whole, self.pending = [], False, None
        elif p.lap > q.lap:
            self._lap_over(q)
            self.whole = p.lap == q.lap + 1
        elif q.fraction > 0.97 and (p.last_lap_ms != q.last_lap_ms or p.fraction < 0.03):
            self._lap_over(q, must_change=True)         # the lap number can stay the same: last lap of a race, out laps
            self.whole = p.session != "race"
        elif p.fraction < q.fraction - 0.002:           # flashback: forget what was undone
            self.points = [x for x in self.points if x.fraction < p.fraction and x.lap_ms < p.lap_ms]
            self.whole = self.whole or p.fraction < 0.03
        self.points.append(p)
        self.prev = p
        return self._store(p)

    def _new_session(self, p):
        self.points, self.whole, self.pending = [], p.fraction < 0.03 or p.fraction > 0.97, None
        now = datetime.now()
        self.session = {"id": f"{now:%Y%m%d-%H%M%S-%f}", "started": now.isoformat(timespec="seconds"),
                        "game": p.game, "track": p.track, "kind": p.session, "length": round(p.length, 1),
                        "start_position": p.position, "demo": self.demo, "laps": [], "map": []}

    def _lap_over(self, last, must_change=False):
        if self.whole:
            # The game can publish the lap time a moment later, so wait for it in _store.
            self.pending = {"points": self.points, "old_ms": last.last_lap_ms, "wait": 20,
                            "must_change": must_change}
        self.points = []

    def _store(self, p):
        w = self.pending
        if not w:
            return False
        w["wait"] -= 1
        if p.last_lap_ms == w["old_ms"] and w["wait"] > 0:
            return False
        self.pending = None
        if w["must_change"] and p.last_lap_ms == w["old_ms"]:
            return False
        ms = p.last_lap_ms
        # Before the line, on the grid or a flying start, reads as the very end of a lap or as less than nothing.
        self.session["length"] = self.session["length"] or round(p.length, 1)       # some games need a lap to measure it
        points = list(dropwhile(lambda x: not 0 <= x.fraction <= 0.9, w["points"]))
        if ms <= 0 or len(points) < 50 or points[0].fraction > 0.03 or points[-1].fraction < 0.97:
            return False
        if abs(points[-1].lap_ms - ms) > 4000:          # that's the time of some other lap
            return False
        at = np.maximum.accumulate([x.fraction for x in points])
        if np.diff(at).max() > 0.05:                    # started over halfway, so a part of it wasn't driven
            return False
        on_grid = lambda values: np.interp(GRID, at, values)
        times = np.interp(GRID, [0, *at, 1], np.maximum.accumulate([0, *(min(x.lap_ms, ms) for x in points), ms]))
        whole = lambda values: [int(x) for x in np.rint(values)]
        notes = Counter(x.note for x in points if x.note)
        for kind in ("out lap", "in lap"):              # can linger for a moment after the line
            if notes[kind] < len(points) / 2:
                del notes[kind]
        self.session["laps"].append({
            "lap": points[-1].lap, "ms": ms, "note": max(notes, key=notes.get) if notes else "",
            "position": p.position, "tyre": points[-1].tyre, "t": whole(times),
            "v": whole(on_grid([x.speed for x in points])),
            "th": whole(on_grid([100 * x.throttle for x in points])),
            "br": whole(on_grid([100 * x.brake for x in points]))})
        if not self.session["map"] and points[0].x is not None:
            self.session["map"] = [[round(float(a), 1), round(float(b), 1)] for a, b in
                                   zip(on_grid([x.x for x in points]), on_grid([x.y for x in points]))]
        self._save()
        return True

    # ---- files

    def _save(self):
        if not self.folder:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{self.session['id']}.json"
        part = path.with_suffix(".part")
        part.write_text(json.dumps(self.session, separators=(",", ":")), encoding="utf-8")
        part.replace(path)
        for old in sorted(self.folder.glob("*.json"))[:-KEEP_SESSIONS]:
            old.unlink()

    def saved(self):
        """Session ids on disk, newest first."""
        return sorted((f.stem for f in self.folder.glob("*.json")), reverse=True) \
            if self.folder and self.folder.exists() else []

    def load(self, session_id):
        if self.session and self.session["id"] == session_id:
            return self.session
        if not self.folder or not re.fullmatch(r"[\d-]+", session_id):
            return None
        try:
            return json.loads((self.folder / f"{session_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"[review] Couldn't open {session_id}: {e!r}")
            return None
