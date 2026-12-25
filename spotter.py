"""Watches the cars around you: who is beside you, and who is chasing you. For the radar and for short calls."""
import math
from collections import deque

import numpy as np

BESIDE = "Car left.", "Car right.", "Three wide, you're in the middle."
CLEAR = "Clear.", "Clear left.", "Clear right."
FAST = "Fast car behind.", "Fast car behind, on your left.", "Fast car behind, on your right."
SHOUTS = (*BESIDE, *CLEAR, *FAST)               # everything it can say, so the voice can have it ready

OVERLAP, CLEAR_OF = 4.8, 7.0                    # metres between the middles: beside you from here, past you from there
NARROW, WIDE = 1.2, 7.0                         # how far to the side counts as beside you
HERE, CLOSE, FAR = 0.3, 0.6, 1.0                # seconds behind you: red, orange, green, and further than that isn't shown
NEARBY, FRONT, SIDE = 12, 17, 12                # metres the radar shows as they are: behind, in front and beside you


class Spotter:
    def __init__(self):
        self.reset()

    def reset(self):
        self.clock = self.began = None
        self.seen = {-1: deque(maxlen=2), 1: deque(maxlen=2)}       # was someone there, the last two times? per side
        self.last = {-1: -math.inf, 1: -math.inf}                   # when someone was last there
        self.told = False, False                                    # what the driver knows: car left, car right
        self.trail = deque()                                        # (time, x, y) where you drove in the last seconds
        self.gaps = {}                                              # car -> [(time, seconds behind you)]
        self.warned = {}                                            # car -> when we last warned for it
        self.cars = []                                              # for the radar, see _picture

    def update(self, snap):
        """What to shout, or an empty text. At most one thing at a time, because each has to be short."""
        if self.clock is not None and not 0 <= snap.clock - self.clock < 5:     # a flashback, or another session
            self.reset()
        if snap.near is None:
            self.cars = []
            return ""
        if snap.clock == self.clock:
            return ""
        self.clock = snap.clock
        chasers = self._chasers(snap)
        self.cars = [] if snap.in_pit or snap.finished else self._picture(snap, chasers)
        if snap.in_pit or snap.finished or snap.safety_car or snap.speed < 40:
            self.told, self.gaps = (False, False), {}
            return ""
        self.began = snap.clock if self.began is None else self.began
        return self._beside(snap) or self._fast(snap.clock, chasers)

    def _beside(self, snap):
        now, there = snap.clock, []
        for side, known in zip((-1, 1), self.told):
            reach = CLEAR_OF if known else OVERLAP
            seen = any(NARROW < side * car.right < WIDE and abs(car.ahead) < reach for car in snap.near)
            self.seen[side].append(seen)
            if seen:
                self.last[side] = now
            # Twice in a row before saying it, and gone for a moment before calling it clear. A fight goes back and forth.
            there.append(now - self.last[side] < 0.8 if known else len(self.seen[side]) == 2 and all(self.seen[side]))
        before, self.told = self.told, tuple(there)
        if self.told == before:
            return ""
        left, right = there
        if left and right:
            return BESIDE[2]
        if left and not before[0]:
            return BESIDE[0]
        if right and not before[1]:
            return BESIDE[1]
        return CLEAR[2] if left else CLEAR[1] if right else CLEAR[0]

    def _chasers(self, snap):
        """{car: (seconds behind you, metres to the right of where you drove, car)}

        In seconds, by looking when you were where they are now: into a corner everyone gets closer in metres without being faster."""
        if not snap.place:
            return {}
        if not self.trail or math.dist(self.trail[-1][1:], snap.place) > 0.5:
            self.trail.append((snap.clock, *snap.place))
        while self.trail and snap.clock - self.trail[0][0] > 8:     # so never the lap before. Empty if you stand still
            self.trail.popleft()
        if len(self.trail) < 3:
            return {}
        trail, out = np.array(self.trail), {}
        start, step = trail[:-1], np.diff(trail, axis=0)
        size = np.maximum(1e-3, np.hypot(step[:, 1], step[:, 2]))
        for car in snap.near:
            if car.ahead > 0:
                continue
            dx, dy = car.x - start[:, 1], car.y - start[:, 2]
            along = np.clip((dx * step[:, 1] + dy * step[:, 2]) / size ** 2, 0, 1)
            aside = (dy * step[:, 1] - dx * step[:, 2]) / size
            away = np.hypot(dx - along * step[:, 1], dy - along * step[:, 2])
            away[size > 120] = np.inf                       # a jump, not something you drove
            i = int(away.argmin())
            if away[i] < 12:                                # further off is another piece of road
                out[car.who] = snap.clock - float(start[i, 0] + along[i] * step[i, 0]), float(aside[i]), car
        return out

    def _fast(self, now, chasers):
        self.gaps = {who: [(t, g) for t, g in self.gaps.get(who, []) if now - t < 5] + [(now, gap)] for who, (gap, _, _) in chasers.items()}
        if any(self.told) or now - self.began < 15:         # already beside you, or still sorting out the start
            return ""
        for who, (gap, aside, _) in sorted(chasers.items(), key=lambda item: item[1][0]):
            t, g = np.array(self.gaps[who]).T
            if g.max() - gap < 0.25 or gap > 2.5:           # not someone who has been sitting behind you for a while
                continue
            t, g = t[t > now - 1.2], g[t > now - 1.2]
            if len(t) < 3 or t[-1] - t[0] < 0.8:
                continue
            closing = -np.polyfit(t - now, g, 1)[0]         # seconds gained on you per second
            if closing > 0.08 and (gap - 0.1) / closing < 3 and now - self.warned.get(who, -math.inf) > 30 \
                    and now - max(self.warned.values(), default=-math.inf) > 8:
                self.warned[who] = now
                return FAST[0 if abs(aside) < 1.5 else 1 if aside < 0 else 2]
        return ""

    @property
    def tight(self):
        """Someone is next to you or about to be."""
        return any(self.told) or any(colour in ("here", "close") for _, _, _, colour, _ in self.cars)

    def _picture(self, snap, chasers):
        """[(car, metres right, metres ahead, colour, seconds behind)] for the radar. Only the first one behind you gets its seconds."""
        out, first = [], min(chasers, key=lambda who: chasers[who][0], default=None)
        for car in snap.near:
            beside = NARROW < abs(car.right) < WIDE and abs(car.ahead) < OVERLAP
            guess = abs(car.ahead) / max(10.0, snap.speed / 3.6)        # for in front, or if you haven't driven far enough to know
            gap, aside, _ = chasers.get(car.who, (guess, 0, None))
            if gap >= FAR and not beside:
                continue
            if -NEARBY < car.ahead < FRONT and abs(car.right) < SIDE:
                right, ahead = car.right, car.ahead
            elif car.who in chasers:                        # squeezed, because a second can be ninety metres
                right, ahead = aside, -NEARBY - 5 * math.log10(max(1.0, math.hypot(car.right, car.ahead) / NEARBY))
            else:
                continue
            colour = "here" if beside else "front" if car.ahead > 0 else "here" if gap < HERE else "close" if gap < CLOSE else "safe"
            out.append((str(car.who), round(right, 2), round(ahead, 2), colour, f"{gap:.1f}" if car.who == first and not beside else ""))
        return out
