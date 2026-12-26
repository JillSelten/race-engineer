"""When to attack and when to defend.

Watches the gap to the car in front of you and the one behind, lap after lap, and knows from your own laps where you can pass on this
track: a long run on full throttle into heavy braking. The call comes just before you brake there, if someone is close enough.
"""
import math
from statistics import median

import numpy as np

from engineer import count
from names import driver_name, start
from review import GRID, STEPS, Lap, find_corners, good_laps

REACH, REACH_HELPED = 0.6, 1.0      # seconds in front of you that you can make up under braking, and with DRS or overtake mode
THREAT, THREAT_HELPED = 0.5, 0.8    # the same for whoever is behind you
LEAD, WINDOW = 5.5, 2.5             # seconds before braking to say it: about two to hear it, the rest to do it
PLACES, RUN, DROP = 3, 250, 80      # how many places to pass a track gets, metres on full throttle before it, km/h to lose there
TREND = 0.15                        # seconds a lap that make it catching up
LOW_BATTERY = 15                    # percent
OLDER = 5                           # laps of tyre age that make a difference
AHEAD, BEHIND = "ahead", "behind"


def places_to_pass(data, metres):
    """[(where you brake, which corner, where the corner before it is)], in steps around the lap. The best place first."""
    lap, found = Lap(data), []
    lows, _ = find_corners(lap.v)
    twice = lambda values: np.concatenate([values[:STEPS], values])         # the run to the first corner starts before the line
    speed, throttle, brake = twice(lap.v), twice(lap.throttle), twice(lap.brake)
    for i, low in enumerate(lows):
        before, here = (lows[i - 1] if i else lows[-1] - STEPS) + STEPS, low + STEPS
        top = before + int(np.argmax(speed[before:here + 1]))
        braking = np.nonzero(brake[top:here + 1] > 10)[0]
        at = top + int(braking[0]) if len(braking) else top
        run, drop = metres * int((throttle[before:at + 1] > 95).sum()), float(speed[top] - speed[here])
        if run >= RUN and drop >= DROP:
            found.append((run * drop, at % STEPS, i + 1, before % STEPS))
    return [place for _, *place in sorted(found, reverse=True)[:PLACES]]


def _key(car):
    return (car.get("name"), car.get("number")) if car else None


class Duel:
    def __init__(self):
        self.reset(None)

    def reset(self, session_id):
        self.session_id, self.prev = session_id, None
        self.places, self.clock = [], None          # where you can pass, and your time at every step of the lap
        self.gaps = {AHEAD: [], BEHIND: []}         # (lap, who, seconds), just after the line
        self.told = {}                              # what was said about whom -> the lap it was said on
        self.spoke = -math.inf                      # when you last heard to attack or defend
        self.counted = 0                            # the last lap that is in the gaps
        self.busy = False                           # a call may come any moment, so this is no time for coaching

    def learn(self, session):
        """A lap was recorded."""
        if good := good_laps(session["laps"]):
            best = min(good, key=lambda l: l["ms"])
            self.clock = np.array(best["t"], float) / 1000
            self.places = places_to_pass(best, (session["length"] or 5000) / STEPS)

    def rate(self, side):
        """Seconds a lap that the gap gets smaller, or None if it's the same car for less than three laps or goes up and down."""
        gaps = [gap for _, _, gap in self.gaps[side]]
        steps = [a - b for a, b in zip(gaps, gaps[1:])]
        if len(steps) < 2 or not (min(steps) > 0 or max(steps) < 0):
            return None
        return median(steps)

    def facts(self):
        """For questions about it."""
        out = {f"catching_car_{AHEAD}_s_per_lap": self.rate(AHEAD), f"car_{BEHIND}_catching_s_per_lap": self.rate(BEHIND)}
        if self.places:
            out["best_corner_to_pass"] = self.places[0][1]
        return {k: round(v, 2) for k, v in out.items() if v is not None}

    def update(self, snap, beside=False, boxing=False, togo=None):
        """[(text, seconds it's worth saying, is it needed in a fight)]. beside: someone is next to you, so it's too late for this.
        boxing: you're coming in this lap. togo: laps left."""
        if snap.session_id != self.session_id or (self.prev and snap.lap < self.prev.lap):
            places, clock = (self.places, self.clock) if snap.session_id == self.session_id else ([], None)
            self.reset(snap.session_id)             # in a flashback you still know the track
            self.places, self.clock = places, clock
        p, self.prev, self.busy = self.prev, snap, False
        racing = snap.session == "race" and not (snap.in_pit or snap.finished or snap.safety_car)
        if not racing:
            self.gaps = {AHEAD: [], BEHIND: []}
            return []
        if p is None or snap.lap < 2:               # the first lap is one big fight
            return []
        out = self._stops(snap, p)
        if snap.lap != self.counted and 0.04 < snap.lap_fraction < 0.2:      # by now you've heard your lap time
            self.counted = snap.lap
            out += self._trend(snap, togo)
        if not beside and not boxing and snap.flag in ("", "green", "penalty"):     # hold your place under yellow and blue
            out += self._moment(snap)
        return out

    def _first(self, what, who, lap, wait=math.inf):
        if lap - self.told.get((what, who), -math.inf) < wait:
            return False
        self.told[what, who] = lap
        return True

    def _stops(self, snap, p):
        """The cars around you that go into the pits."""
        out = []
        for car, before, text in ((snap.car_ahead, p.car_ahead, "{} is boxing. Push now."),
                                  (snap.car_behind, p.car_behind, "{} behind you is boxing. Push now to stay ahead.")):
            name = driver_name(car)
            if name and before and _key(car) == _key(before) and car.get("in_pit") and not before.get("in_pit") \
                    and self._first("boxing", _key(car), snap.lap, 3):
                out.append((text.format(start(name)), 8, True))
        return out

    def _trend(self, snap, togo):
        """Once a lap: is the gap shrinking? At most one call, about whoever gets there first."""
        found = []
        for side, gap, car in (AHEAD, snap.gap_ahead_s, snap.car_ahead), (BEHIND, snap.gap_behind_s, snap.car_behind):
            who, seen = _key(car), self.gaps[side]
            if gap is None or (car and car.get("in_pit")) or (seen and seen[-1][1] != who):
                seen.clear()
            if gap is None:
                continue
            seen.append((snap.lap, who, gap))
            del seen[:-4]
            rate = self.rate(side)
            if rate and rate >= TREND and gap > 1:
                laps = max(1, round((gap - REACH) / rate))
                if laps <= 6 and (togo is None or laps < togo):
                    found.append((laps, side, who, car, rate))
        for laps, side, who, car, rate in sorted(found, key=lambda f: f[0]):
            if self._first(side, who, snap.lap, 4):
                name, theirs = driver_name(car), (car or {}).get("tyre_age_laps")
                older = theirs - snap.tyre_age if theirs is not None else 0
                if side == AHEAD:
                    text = f"You're catching {name or 'the car ahead'}, {rate:.1f} a lap. You'll be there in about {count(laps, 'lap')}."
                    tyres = f" Their tyres are {older} laps older than yours." if older >= OLDER else ""
                else:
                    text = f"{start(name) if name else 'The car behind'} is catching you, {rate:.1f} a lap. " \
                           f"They'll be here in about {count(laps, 'lap')}."
                    tyres = f" Their tyres are {-older} laps fresher than yours." if older <= -OLDER else ""
                return [(text + tyres, 12, False)]
        return []

    def _moment(self, snap):
        """Just before a place to pass."""
        if self.clock is None or not self.places:
            return []
        now, lap = float(np.interp(snap.lap_fraction, GRID, self.clock)), self.clock[-1]
        left, run = min(((self.clock[at] - now) % lap, (self.clock[at] - self.clock[since]) % lap) for at, _, since in self.places)
        ahead, behind = snap.gap_ahead_s, snap.gap_behind_s
        helped, they_are = snap.drs or snap.overtake_ready, bool(snap.car_behind and snap.car_behind.get("drs_or_overtake_mode"))
        attack = ahead is not None and ahead < (REACH_HELPED if helped else REACH)
        defend = behind is not None and behind < (THREAT_HELPED if they_are else THREAT)
        self.busy = (attack or defend) and LEAD - WINDOW <= left <= LEAD + 4
        if not self.busy or left > min(LEAD, run) or abs(snap.clock - self.spoke) < 15:     # first finish the corner before it
            return []
        if defend and (not attack or behind < ahead):
            what, who, text = "defend", snap.car_behind, "Defend into the next corner, cover the inside."
        elif snap.ers_percent is not None and snap.ers_percent < LOW_BATTERY and not helped:
            what, who, text = "battery", snap.car_ahead, "Your battery is low. Charge it first, then attack."
        else:
            what, who, text = "attack", snap.car_ahead, "Attack into the next corner."
        if not self._first(what, _key(who), snap.lap, 2):
            return []
        self.spoke = snap.clock
        return [(text, 2.5, True)]


def answer(snap, plan):
    """When the driver asks if they should attack or defend."""
    if snap.session != "race":
        return "Save that for the race."
    if "gaps" in snap.missing:
        return f"{snap.game} doesn't give me gaps."
    ahead, behind = snap.gap_ahead_s, snap.gap_behind_s
    if not ahead and not behind:
        return "There's nobody close enough to fight."
    who = lambda gap, car, side: f"{start(driver_name(car))} is {gap:.1f} seconds {side}." if driver_name(car) else f"{gap:.1f} to the car {side}."
    if behind and behind < 1 and behind < (ahead or math.inf):
        rate = plan.get("car_behind_catching_s_per_lap", 0)
        return f"Defend. {who(behind, snap.car_behind, BEHIND)}" + (f" They're catching you, {rate:.1f} a lap." if rate >= TREND else "")
    if not ahead:
        return f"Nobody ahead. {who(behind, snap.car_behind, BEHIND)}"
    rate = plan.get("catching_car_ahead_s_per_lap", 0)
    text = f"{'Attack.' if ahead < 1 else 'Not yet.'} {who(ahead, snap.car_ahead, AHEAD)}"
    if rate >= TREND:
        text += f" You're catching them, {rate:.1f} a lap."
    elif rate <= -TREND:
        text += f" They're pulling away, {-rate:.1f} a lap."
    return text + (f" Your best chance to pass is into corner {plan['best_corner_to_pass']}." if "best_corner_to_pass" in plan else "")
