"""Live coaching: a short tip just before the corners where you're losing time.

Every corner is compared with your own fastest run through it this session, so a tip is always something you've done before.
"""
import numpy as np

from review import GRID, STEPS, Lap, find_corners, good_laps, split

WORTH_SAYING = 0.08     # seconds lost in a corner before it gets a tip
LEAD = 7.5              # seconds before braking: about one to start talking, two to say it, the rest to react
EARLY = 14              # corners this close after the line clash with the lap report, so they get their tip before the line
WINDOW = 3
MOST_METRES = 20        # move a braking point in small steps
GAVE_UP = 3             # seconds down on your best: not a serious lap, so no sector times


def advice(mine, best):
    """What to do differently, from two corner measurements (see Lap.corner)."""
    gap = lambda i: mine[i] - best[i] if mine[i] is not None and best[i] is not None else 0
    brake, speed, power = gap(1), gap(2), gap(3)
    metres = min(MOST_METRES, 5 * round(abs(brake) / 5))
    tips = []
    if brake > 10 and (speed < -3 or power > 10):
        tips.append(f"brake {metres} m earlier")
    elif brake < -10:
        tips.append(f"brake {metres} m later")
    if power > 10:
        tips.append("get on the throttle earlier")
    if not tips and speed < -3:
        tips.append("carry more speed through the middle")
    return " and ".join(tips)


class Coach:
    def __init__(self):
        self.uid, self.plan, self.ideas, self.coached = None, [], [], []
        self.clock = self.last = self.delta = None      # delta: seconds against your best lap, right now
        self.driven = []                                # (place on the lap, lap time) since the line, empty if you didn't start there

    def lap_done(self, session, most):
        """Pick the corners to work on next. Returns praise if the last tips helped."""
        self.plan = self.ideas = []
        good = good_laps(session["laps"])
        if not good:
            return ""
        best, last = Lap(min(good, key=lambda l: l["ms"])), good[-1]["lap"]
        self.clock = best.t / 1000                      # seconds into the lap at every step
        if not most or len(good) < 2:
            return ""
        self.lows, borders = find_corners(best.v)
        metres = (session["length"] or 5000) / STEPS
        table = {l["lap"]: split(l, self.lows, borders, metres) for l in good}
        praise = self._praise(table, last)
        ideas = []
        for i, low in enumerate(self.lows):
            fastest = min((row[i] for row in table.values()), key=lambda r: r[0])
            lost, tip = table[last][i][0] - fastest[0], advice(table[last][i], fastest)
            if lost >= WORTH_SAYING and tip:
                brake_at = self.clock[min(STEPS, round(fastest[1] / metres))] if fastest[1] is not None else self.clock[low]
                ideas.append({"lost": lost, "corner": i + 1, "low": low, "tip": tip, "at": brake_at, "from": last,
                              "lead": LEAD if brake_at >= EARLY else brake_at + 4})
        self.ideas = sorted(ideas, key=lambda idea: -idea["lost"])[:most]
        self.plan = list(self.ideas)
        return praise

    def _praise(self, table, last):
        found = 0.0
        for c in self.coached:
            near = [i for i, low in enumerate(self.lows) if abs(low - c["low"]) <= 10]
            if c["lap"] == last and near and c["from"] in table:
                found += table[c["from"]][near[0]][0] - table[last][near[0]][0]
        self.coached = [c for c in self.coached if c["lap"] > last]
        return f"That's better. You found {found:.1f} seconds where I coached you." if found >= 0.1 else ""

    def feed(self, p, busy=False):
        """Take one Point. Returns a tip when it's the moment to say it, and you're not too busy to listen."""
        if p.uid != self.uid:
            self.uid, self.plan, self.ideas, self.coached = p.uid, [], [], []
            self.clock = self.last = self.delta = None
            self.driven = []
        elif not self._follow(p) and p.session == "time trial":
            self.plan = list(self.ideas)                # started over, so you haven't used these tips yet
        run_up = p.session == "time trial" and not self.driven
        if busy or not self.plan or p.note in ("pit stop", "safety car", "out lap", "in lap"):
            return ""
        lap, now = self.clock[-1], float(np.interp(p.fraction, GRID, self.clock))
        until = lambda moment: (moment - now) % lap
        for idea in self.plan:
            if run_up and idea["at"] >= now:
                continue                                # this bit before the line doesn't count
            left, latest = until(idea["at"]), idea["lead"] - WINDOW
            if latest <= left <= idea["lead"]:
                after = [left - until(self.clock[low]) for low in self.lows if until(self.clock[low]) < left]
                if after and min(after) >= latest:
                    continue                            # there's time to finish the corners before it first
                self.plan.remove(idea)
                self.coached.append({**idea, "lap": p.lap + (idea["at"] < now)})
                where = ("Next corner", "Corner after this one")[len(after)] if len(after) < 2 \
                    else f"Corner {idea['corner']}"
                return f"{where}, {idea['tip']}."
        return ""

    def _follow(self, p):
        """Keep track of the lap from the line on. Starting over puts you somewhere else on the track with a new lap time, and then
        that time says nothing until you're back at the line. A flashback is fine: that also brings back the time you had there.
        Returns False at the moment you start over."""
        before, self.driven = self.driven, []
        if p.fraction < 0.03 and p.lap_ms < 5000 and (not before or p.lap_ms < before[-1][1]):
            self.driven = [(p.fraction, p.lap_ms)]
            return not before or before[-1][0] > 0.95
        if not before:
            return True
        if p.fraction < before[-1][0]:
            before = [b for b in before if b[0] <= p.fraction]
            if not before or abs(p.lap_ms - before[-1][1]) > 1500:
                return False
        elif p.fraction - before[-1][0] > 0.05 or p.lap_ms < before[-1][1]:
            return False
        self.driven = before + [(p.fraction, p.lap_ms)]
        return True

    def split(self, p):
        """Compare this lap with your best one. Returns a call at the end of the first two sectors. Call after feed."""
        q, self.last = self.last, p
        if self.clock is None or p.note or p.fraction <= 0 or not self.driven:
            self.delta = None
            return ""
        self.delta = p.lap_ms / 1000 - float(np.interp(p.fraction, GRID, self.clock))
        if q is None or p.lap != q.lap or p.sector not in (1, 2) or p.sector != q.sector + 1 or self.delta > GAVE_UP:
            return ""
        name = "First" if p.sector == 1 else "Second"
        if abs(self.delta) < 0.05:
            return f"{name} sector, same as your best."
        return f"{name} sector, {abs(self.delta):.1f} {'slower' if self.delta > 0 else 'faster'}."
