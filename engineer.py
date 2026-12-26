"""Decides what the engineer says without being asked, and works out fuel and tyre strategy."""
import math
from collections import deque
from dataclasses import dataclass, replace
from statistics import median

from names import driver_name, start

URGENT, NORMAL, CHAT = 0, 1, 2
TIMED = ("qualifying", "time trial")        # sessions that are all about one lap
FIGHT = 0.6                                 # seconds between you and someone else
SLOW_LAP = 1.07                             # this much slower than your best is a cool-down lap or a spin
TOPICS = {"laps": "Lap and sector times, time left", "position": "Places won and lost", "gaps": "Cars close to you",
          "spotter": "Car left, car right and fast cars behind you", "duel": "When to attack and when to defend",
          "fuel": "Fuel", "pit": "Pit window and box calls", "tyres": "Tyres", "weather": "Weather", "flags": "Flags and safety cars",
          "damage": "Damage and penalties", "news": "Race news, like fastest laps",
          "setup": "Setup ideas and reviews"}


@dataclass
class Call:
    text: str
    priority: int = NORMAL
    ttl: float = 12.0        # seconds before it's too old to be worth saying
    topic: str = ""          # one of TOPICS, or empty for things that are always said
    brief: bool = False      # short and useful enough to say in the middle of a fight, like everything urgent


def tidy(number):
    """One digit after the point, but only if it says something: 6.5, 7."""
    return f"{number:.1f}".removesuffix(".0")


def count(number, word):
    """1 lap, 2 laps, 1.5 laps."""
    return f"{tidy(number)} {word}{'' if tidy(number) == '1' else 's'}"


def lap_time(ms):
    minutes, rest = divmod(round(ms / 100), 600)
    return f"{minutes}:{rest / 10:04.1f}" if minutes else f"{rest / 10:.1f}"


def difference(ms):
    """A gap in seconds. Small ones get an extra digit, because they decide places in qualifying."""
    ms = max(10, abs(ms))
    return f"{ms / 1000:.1f}" if ms >= 95 else f"{ms / 1000:.2f}"


def off_the_front(snap, best):
    """How far your best lap is from the next place and from P1. Empty if we don't know."""
    if not best or snap.position < 2 or snap.next_ms > best:
        return ""
    parts = [f"{difference(best - snap.next_ms)} off P{snap.position - 1}"] if snap.next_ms else []
    if (snap.position > 2 or not parts) and 0 < snap.fastest_ms <= best:       # most games only share the time of P1
        parts.append(f"{difference(best - snap.fastest_ms)} off P1")
    return ", ".join(parts) + "." if parts else ""


def drop_zone(snap):
    return f"You're in the drop zone. P{snap.last_safe} is the last safe place." \
        if snap.last_safe and snap.position > snap.last_safe else ""


class Engineer:
    def __init__(self, config):
        self.cfg = config
        self.name = ""                              # what to call the driver
        self.reset(None)

    def reset(self, snap):
        self.session_id = snap.session_id if snap else None
        self.prev = None
        self.best = (snap.best_ms or None) if snap else None
        self.record = snap.record_ms if snap else 0
        self.burn, self.wear_rate = deque(maxlen=5), deque(maxlen=5)
        self.lap_times = deque(maxlen=5)
        self.lap_start, self.lap_clean, self.crossed_at = None, False, -math.inf
        self.report_at = None
        self.stops, self.stop_ms = snap.pit_stops if snap else 0, 0
        self.stopped_on = snap.lap if snap and snap.pit_stops else 0    # lap of your last stop
        self.box_lap = 0                            # the lap we told you to come in on
        self.position_said = snap.position if snap else 0
        self.position_since = None
        self.fight_at, self.fighting = -math.inf, False
        self.yellow_at = None                       # when you last had the yellow flag we told you about
        self.holding = False                        # the safety car is gone, but you can't pass yet
        self.reaction = None                        # seconds, at the start
        self.rivals = None, None                    # the drivers ahead and behind you, before a place changed
        self.said = {}
        self.clock_out = 0                          # the lap you were on when the time ran out

    # ---- strategy numbers, also handed to the AI

    def pit_plan(self, snap):
        """(ideal lap, latest lap) of your next stop in F1's own strategy, or None. A plan from before your last stop is old."""
        if snap.session != "race" or not snap.pit_window or snap.finished:
            return None
        ideal, latest = snap.pit_window[0], max(snap.pit_window)
        return (ideal, latest) if self.stopped_on < ideal <= snap.total_laps and latest >= snap.lap else None

    def limits(self, snap):
        return self.cfg["tyre_wear"][{"F1": "f1", "Assetto Corsa": "assetto_corsa"}.get(snap.game, "other")]

    def laps_to_go(self, snap):
        """Laps left from this exact point on track, or None outside a race."""
        if snap.session != "race":
            return None
        if snap.total_laps:
            return max(0.0, snap.total_laps - snap.lap + 1 - snap.lap_fraction)
        if snap.time_left_s and self.lap_times:
            pace = median(self.lap_times) / 1000
            return math.ceil(snap.lap_fraction + snap.time_left_s / pace) + snap.extra_lap - snap.lap_fraction
        if snap.extra_lap and self.clock_out:
            return max(0.0, self.clock_out + 2 - snap.lap - snap.lap_fraction)
        return None

    def strategy(self, snap):
        out = {"laps_to_go": self.laps_to_go(snap), "best_lap_ms": self.best, "reaction_s": self.reaction}
        if plan := self.pit_plan(snap):
            out["box_lap"], out["box_latest"] = plan
        if self.burn:
            per_lap = median(self.burn)
            out["fuel_per_lap"] = per_lap
            out["laps_of_fuel"] = snap.fuel / per_lap
            if out["laps_to_go"] is not None:
                out["fuel_margin_laps"] = out["laps_of_fuel"] - out["laps_to_go"]
        if self.wear_rate:
            rate = median(self.wear_rate)
            out["wear_per_lap"] = rate
            out["laps_until_tyres_worn_out"] = max(0.0, (self.limits(snap)["box"] - max(snap.wear)) / rate)
        return {k: round(v, 2) for k, v in out.items() if v is not None}

    # ---- automatic calls

    def _once(self, key, now, cooldown=math.inf):
        if now - self.said.get(key, -math.inf) < cooldown:
            return False
        self.said[key] = now
        return True

    def watch_fight(self, snap, tight, now):
        """In a fight you only want to hear what you need right then. It counts for a few seconds longer, because it goes back and forth."""
        close = any(gap is not None and gap < FIGHT for gap in (snap.gap_ahead_s, snap.gap_behind_s))
        if snap.session != "race" or snap.in_pit or snap.finished or snap.safety_car or snap.speed < 40:
            self.fight_at = -math.inf
        elif tight or close:
            self.fight_at = now
        self.fighting = now - self.fight_at < 5

    def update(self, snap, now):
        p, trial = self.prev, snap.session == "time trial"
        # New session, or a flashback / restart took us back in time.
        if snap.session_id != self.session_id or (p and snap.lap < p.lap and not trial):
            self.reset(snap)
            p = None
        over_the_line = p and p.lap_fraction > 0.9 and snap.lap_fraction < 0.1
        started_over = trial and p and (snap.lap < p.lap or snap.clock < p.clock or (
            abs(snap.lap_fraction - p.lap_fraction) > 0.1 and not over_the_line))
        if p is None or started_over:
            self.prev = snap
            # A lap only counts if we saw it from the start line. A race starts just behind it.
            at_line = snap.lap_fraction < 0.05 or (snap.lap_fraction > 0.95 and snap.session == "race")
            self.lap_start, self.lap_clean = snap, at_line and not snap.in_pit
            if started_over:                        # the best lap and everything already said still stand
                return []
            self.report_at = None
            hello = f"Radio check, {self.name}." if self.name else "Radio check."
            named = snap.track and not snap.track.startswith("track ")      # Forza only gives a number
            where = f" {snap.session.capitalize()} at {snap.track}." if named else ""
            return [Call(f"{hello}{where} I'm with you.", CHAT, brief=True)]

        calls = []
        if p.time_left_s > 0 >= snap.time_left_s:
            self.clock_out = snap.lap
        if snap.in_pit or snap.fuel > p.fuel + 0.5:
            self.lap_clean = False
        if max(snap.wear) < max(p.wear) - 1:        # fresh tyres
            self.wear_rate.clear()
            for key in ("wear_warn", "wear_box", "plan_box"):
                self.said.pop(key, None)
        # Outside races the first time over the line may not change the lap number.
        new_lap = snap.lap > p.lap or (snap.session != "race" and over_the_line)
        if new_lap:
            self._lap_done(snap, p, now)
            calls += self._laps_left(snap, now) + self._box_calls(snap, now)
        elif self.report_at is None and snap.record_ms:
            self.record = snap.record_ms            # kept as it was while the lap report is on its way

        calls += self._incidents(snap, p, now)
        calls += self._pit_stop(snap, p)
        # The last lap of qualifying ends the session, and that's the one you want to hear about.
        if self.report_at and now >= self.report_at and not (snap.finished and snap.session == "race"):
            self.report_at = None
            calls += self._race_lap(snap, now) if snap.session == "race" else self._timed_lap(snap, now)
        if not snap.finished:
            calls += self._racing(snap, p, now)
            if snap.session != "race":
                calls += self._timed(snap, p, now, new_lap)
        self.prev = snap
        return calls

    def _lap_done(self, snap, p, now):
        start = self.lap_start
        if snap.session != "race" and now - self.crossed_at < 3:
            self.lap_start = snap                   # the lap number followed a moment after the line
            return
        self.crossed_at = now
        if self.lap_clean and snap.lap == start.lap + 1:
            used = start.fuel - snap.fuel
            worn = max(b - a for a, b in zip(start.wear, snap.wear))
            if used > 0.01 and not snap.safety_car:
                self.burn.append(used)
            if worn > 0.001 and not snap.safety_car:
                self.wear_rate.append(worn)
        self.report_clean, self.report_valid = self.lap_clean, not p.lap_invalid
        self.lap_start, self.lap_clean = snap, not snap.in_pit
        self.report_at = now + 1.0                  # let the game publish the new lap time and gaps

    def _laps_left(self, snap, now):
        """Said right at the line, so you know it as the lap starts. The lap time comes after it."""
        # The place on track can lag behind the lap number for a moment, so count from the line itself.
        left = self.laps_to_go(replace(snap, lap_fraction=0.0))
        if left == 1 and self._once("last_lap", now):
            return [Call("Last lap. Bring it home.", URGENT, topic="laps")]
        if left in (2, 3, 5, 10) and self._once(f"left{left:.0f}", now):
            return [Call(f"{left:.0f} laps to go.", topic="laps", brief=True)]
        return self._last_chance(snap, now)

    def _box_calls(self, snap, now):
        """At the line too: what F1's own strategy wants, so its engineer can be switched off."""
        calls = []
        if snap.to_serve and not snap.in_pit:
            calls.append(Call("You still have a penalty to serve. Come through the pits to serve it.", URGENT, topic="pit"))
        if snap.pit_open and snap.pit_closes == snap.lap and not snap.in_pit and self._once("window_last", now):
            self.box_lap = snap.lap
            calls.append(Call("Last lap of the pit window. Box this lap, box, box.", URGENT, topic="pit"))
        plan = self.pit_plan(snap)
        if not plan or snap.in_pit or self.laps_to_go(replace(snap, lap_fraction=0.0)) == 1:
            return calls
        ideal, latest = plan
        if snap.lap >= ideal and self._once("window_open", now):
            self.box_lap = snap.lap
            self._once("plan_box", now)
            rejoin = f" You'd come out around P{snap.pit_rejoin}." if snap.pit_rejoin else ""
            calls.append(Call(f"The pit window is open. Box this lap, box, box.{rejoin}", URGENT, topic="pit"))
        elif snap.lap == latest and self._once("window_last", now):
            self.box_lap = snap.lap
            calls.append(Call("Last lap of the pit window. Box this lap, box, box.", URGENT, topic="pit"))
        elif snap.lap == ideal - 1 and self._once("window_next", now):
            calls.append(Call("Pit window opens next lap.", topic="pit", brief=True))
        elif snap.lap < ideal - 1 and self._once("window_plan", now):
            late = f", lap {latest} at the latest" if latest > ideal else ""
            calls.append(Call(f"The plan is to box on lap {ideal}{late}.", topic="pit"))
        return calls

    def _pit_stop(self, snap, p):
        """Before the pit entry, in the pits and on the way out."""
        if snap.session != "race":
            return []
        if snap.in_pit:
            self.stopped_on, self.stop_ms = snap.lap, max(self.stop_ms, snap.pit_stop_ms)
            return []
        if p.in_pit and snap.pit_stops > self.stops:
            took = f" The stop took {self.stop_ms / 1000:.1f} seconds." if 1000 < self.stop_ms < 60000 else ""
            self.stops, self.stop_ms = snap.pit_stops, 0
            self.position_said, self.position_since = snap.position, None      # places lost in the pits aren't news
            for key in ("window_plan", "window_next", "window_open", "window_last"):
                self.said.pop(key, None)
            return [Call(f"You're out in P{snap.position}.{took}", topic="pit", brief=True)] if snap.position else []
        if snap.pit_open and not p.pit_open:
            return [Call("The pit window is open.", topic="pit", brief=True)]
        if self.box_lap == snap.lap == p.lap and p.lap_fraction < 0.8 <= snap.lap_fraction:
            return [Call("Box, box.", URGENT, 4, "pit")]
        return []

    def _last_chance(self, snap, now):
        if snap.session == "qualifying" and self.best and not snap.in_pit \
                and 0 < snap.time_left_s < self.best / 1000 and self._once("last_run", now):
            return [Call("The clock runs out on this lap. Make it count.", URGENT, topic="laps")]
        return []

    def _race_lap(self, snap, now):
        parts, plan = [], self.strategy(snap)
        ms = snap.last_lap_ms
        if ms > 0:
            if self.report_clean:
                self.lap_times.append(ms)
            is_best = self.report_clean and self.report_valid and (self.best is None or ms < self.best)
            improved = is_best and self.best is not None
            if is_best:
                self.best = ms
            if is_best and self.record and ms < self.record:
                parts.append(f"New personal best, {lap_time(ms)}, {difference(self.record - ms)} faster than before")
                self.record = ms
            elif (snap.lap - 1) % self.cfg["lap_report_every"] == 0 or improved:
                parts.append(f"Nice, {lap_time(ms)}, that's your best so far" if improved
                             else f"That was a {lap_time(ms)}")
        if snap.position:
            parts.append(f"You're P{snap.position}")
        gaps = [f"{snap.gap_ahead_s:.1f} to the car ahead"] if snap.gap_ahead_s else []
        gaps += [f"{snap.gap_behind_s:.1f} to the one behind"] if snap.gap_behind_s else []
        if gaps:
            parts.append(", ".join(gaps))
        calls = [Call(". ".join(parts) + ".", topic="laps")] if parts else []

        togo = plan.get("laps_to_go")
        if togo is None:
            return calls
        margin = plan.get("fuel_margin_laps")
        if len(self.burn) < 2:                      # one lap is too little to raise an alarm on
            margin = None
        if margin is not None and margin <= -0.05 and self._once("fuel_short", now, 180):
            calls.append(Call(f"Fuel is short by {count(-margin, 'lap')}. Lift and coast.", URGENT, topic="fuel"))
        elif margin is not None and margin > 1.5 and togo <= 10 and self._once("fuel_rich", now):
            calls.append(Call(f"Fuel is good, {count(margin, 'lap')} in hand. You can push.", topic="fuel"))
        tyres = plan.get("laps_until_tyres_worn_out")
        if tyres is not None and len(self.wear_rate) >= 2 and 0 < tyres < togo - 1 and tyres <= 5 \
                and self._once("plan_box", now):
            calls.append(Call("Tyres have less than a lap left. Box this lap, box, box." if tyres < 1 else
                              f"Tyres have about {count(math.floor(tyres), 'lap')} left in them. Plan to box soon.",
                              topic="tyres"))
        return calls

    # ---- practice, qualifying and time trial

    def _timed_lap(self, snap, now):
        """After the line: the lap time, but only of a real lap, and what it's worth."""
        calls, ms, best, record = [], snap.last_lap_ms, self.best, self.record
        real = self.report_clean and ms > 0 and (not best or ms < best * SLOW_LAP)
        if real and not self.report_valid:
            calls.append(Call(f"{lap_time(ms)}, but that lap doesn't count.", topic="laps"))
        elif real:
            self.lap_times.append(ms)
            better = not best or ms < best
            if better:
                self.best = ms
            if record and ms < record:
                self.record = ms
                parts = [f"New personal best, {lap_time(ms)}, {difference(record - ms)} faster than before."]
            elif better:
                parts = [f"Nice, {lap_time(ms)}, that's your best so far." if best else f"That was a {lap_time(ms)}."]
                if snap.session == "time trial" and record and ms > record:
                    parts.append(f"{difference(ms - record)} off your personal best.")
            else:
                parts = [f"{lap_time(ms)}, {difference(ms - best)} off your best."]
            if better and snap.rival_ms and ms < snap.rival_ms and not (best and best < snap.rival_ms):
                parts.append("That beats your rival.")
            if better and snap.session == "qualifying" and snap.position:
                parts += [f"You're P{snap.position}.", off_the_front(snap, ms), drop_zone(snap)]
                self.position_said, self.position_since = snap.position, None
            calls.append(Call(" ".join(filter(None, parts)), topic="laps"))

        calls += self._last_chance(snap, now)           # this may have been your first real lap time
        if snap.session != "time trial" and self.strategy(snap).get("laps_of_fuel", 99) < 2 \
                and self._once("fuel_low", now, 180):
            calls.append(Call("Fuel for less than two laps. Come in soon.", URGENT, topic="fuel"))
        return calls

    def _timed(self, snap, p, now, new_lap):
        """During the lap."""
        calls = []
        if snap.lap_invalid and (new_lap or not p.lap_invalid) and self.lap_clean:
            calls.append(Call("Track limits. This lap won't count.", URGENT, 5, "laps"))
        if snap.session == "time trial":
            return calls
        for minutes in (10, 5, 2):
            if p.time_left_s > minutes * 60 >= snap.time_left_s > 0 and self._once(f"clock{minutes}", now):
                calls.append(Call(f"{minutes} minutes left.", topic="laps"))
        if snap.session == "qualifying" and snap.time_left_s > 5:
            if p.in_pit and not snap.in_pit and self._once("out_lap", now, 60):
                calls.append(Call("Out lap. Warm up the tyres and find some space.", topic="laps"))
            if snap.lap_type == "out lap" and p.lap_fraction < 0.92 <= snap.lap_fraction:
                calls.append(Call("Flying lap coming up. Push.", URGENT, 4, "laps"))
        return calls

    # ---- any session

    def _incidents(self, snap, p, now):
        calls = []
        if snap.finished and not p.finished:
            place = f" P{snap.position}." if snap.session in ("race", "qualifying") and snap.position else ""
            calls.append(Call(f"Chequered flag.{place} Good job{', ' + self.name if self.name else ''}.", URGENT))
        calls += self._news(snap, now)
        if snap.safety_car != p.safety_car:
            self.holding = False
            if snap.safety_car:
                self.said.pop("green", None)
                self.said.pop("ending", None)
                text = f"{snap.safety_car.capitalize()}, {snap.safety_car}. Mind your delta."
                togo = self.laps_to_go(snap)
                worn = togo and togo > 5 and max(snap.wear) > self.limits(snap)["warn"] * 0.6
                if worn or (togo and togo > 1 and self.pit_plan(snap)):
                    text += " This could be a cheap stop. Consider boxing."
                calls.append(Call(text, URGENT, topic="flags"))
            elif snap.game == "F1" and p.safety_car == "safety car" and "green" not in self.said and 0.1 < snap.lap_fraction:
                self.holding = True                 # no passing until the race resumes, at the line if the game doesn't say when
                calls += self._ending(p.safety_car, snap, now)
            else:
                calls += self._green(snap, now)
        elif self.holding and snap.lap > p.lap:
            calls += self._green(snap, now)
        if snap.flag != p.flag and snap.flag and self._once("flag_" + snap.flag, now, 15):
            text = {"yellow": "Yellow flag, be careful.", "blue": "Blue flag, let them by.",
                    "black": "Black flag. We're out of this one.", "penalty": "We have a penalty."}.get(snap.flag)
            if text:
                calls.append(Call(text, URGENT, 5, "flags"))
            if snap.flag == "yellow":
                self.yellow_at = now
        calls += self._yellow_over(snap, now)
        if snap.to_serve and snap.to_serve != p.to_serve:
            calls.append(Call(f"You have a {snap.to_serve} penalty. Come through the pits to serve it.", URGENT, topic="damage"))
        if snap.penalties_s > p.penalties_s:
            calls.append(Call(f"Penalty. {count(snap.penalties_s, 'second')} in total.", URGENT, topic="damage"))
        if snap.game == "F1" and snap.warnings > p.warnings and snap.session == "race":
            calls.append(Call(f"Track limits. That's {count(snap.warnings, 'warning')}.", topic="damage"))
        step = 10 if snap.game == "F1" else 15
        hurt = [part for part, value in snap.damage.items() if value >= p.damage.get(part, 0) + step
                or ("fault" in part and part not in p.damage)]
        if hurt:
            fault = lambda part: part if "fault" in part else part + " damage"
            calls.append(Call(f"We have {' and '.join(fault(h) for h in hurt)}.", URGENT, topic="damage"))
        return calls

    def _ending(self, which, snap, now):
        ready = [Call(f"{which.capitalize()} ending. Get ready to go.", URGENT, topic="flags")]
        return ready if not snap.finished and self._once("ending", now) else []

    def _green(self, snap, now):
        self.holding = False
        return [Call("Green flag, green flag. The race is on.", URGENT, 5, "flags")] if not snap.finished and self._once("green", now) else []

    def _yellow_over(self, snap, now):
        """Say when the yellow flag you were told about is gone. Between two parts of the track it can be away for a moment."""
        if self.yellow_at is None:
            return []
        if snap.safety_car or self.holding or snap.in_pit or snap.finished:
            self.yellow_at = None                   # that's another story
        elif snap.flag == "yellow":
            self.yellow_at = now
        elif snap.flag == "green" or (not snap.flag and now - self.yellow_at >= 1.5):
            self.yellow_at = None
            self.said.pop("flag_yellow", None)      # a new one is news again
            return [Call("Green flag.", URGENT, 4, "flags")]
        return []

    def _news(self, snap, now):
        calls = []
        for kind, *what in snap.news:
            if kind == "red flag":
                calls.append(Call("Red flag. Slow down and come back to the pits.", URGENT, topic="flags"))
            elif kind == "safety car":
                calls += self._green(snap, now) if what[1] else self._ending(what[0], snap, now)
            elif kind == "start":
                self.reaction = what[0]
                calls.append(Call(f"Your reaction at the start was {what[0]:.2f} seconds.", ttl=6, topic="news", brief=True))
            elif snap.session == "race" and not snap.finished:
                name, mine = start(driver_name(what[0])), what[1]
                if kind == "out" and name and not mine:
                    calls.append(Call(f"{name} is out of the race.", topic="news"))
                elif kind == "fastest lap" and snap.lap > 2:        # on the first laps everyone sets one
                    if mine:
                        calls.append(Call("You have the fastest lap of the race.", topic="news"))
                    elif name and self._once("fastest", now, 60):
                        calls.append(Call(f"{name} has the fastest lap, {lap_time(what[2])}.", topic="news"))
        return calls

    def _racing(self, snap, p, now):
        calls, limits = [], self.limits(snap)
        wear = max(snap.wear)
        togo = self.laps_to_go(snap)
        if not snap.in_pit and (togo is None or togo > 1) and snap.session != "time trial":
            if wear >= limits["box"] and self._once("wear_box", now):
                self._once("wear_warn", now)
                self.box_lap = snap.lap
                calls.append(Call("Tyres are finished. Box this lap, box, box.", URGENT, topic="tyres"))
            elif wear >= limits["warn"] and self._once("wear_warn", now):
                corner = ("front left", "front right", "rear left", "rear right")[snap.wear.index(wear)]
                calls.append(Call(f"Tyres are getting worn, {corner} is the worst at {wear:.0f} percent.",
                                  topic="tyres"))
        # On a flying lap nobody eases off for hot tyres.
        if max(snap.tyre_temp) > limits["hot"] and not snap.in_pit and snap.session not in TIMED \
                and self._once("hot", now, 120):
            axle = "Fronts" if snap.tyre_temp.index(max(snap.tyre_temp)) < 2 else "Rears"
            calls.append(Call(f"{axle} are overheating. Ease off a little.", topic="tyres"))
        if snap.rain_in_min is not None and p.rain_in_min is None and self._once("rain", now, 300):
            when = f"in about {count(snap.rain_in_min, 'minute')}" if snap.rain_in_min else "very soon"
            calls.append(Call(f"Rain expected {when}.", topic="weather"))
        wet_now, wet_before = "rain" in snap.weather or snap.weather == "storm", \
            "rain" in p.weather or p.weather == "storm"
        if wet_now and not wet_before and self._once("raining", now, 120):
            dry = snap.tyre in ("soft", "medium", "hard")
            calls.append(Call("It's raining." + (" Think about intermediates." if dry else ""), URGENT,
                              topic="weather"))

        race = snap.session == "race" and not snap.in_pit
        if race or (snap.session == "qualifying" and self.best):
            # Only announce a place once it has held for a few seconds. In qualifying others move you down in bursts.
            if snap.position == self.position_said or not snap.position:
                self.position_since = None
            elif self.position_since is None or snap.position != p.position:
                if self.position_since is None:
                    self.rivals = p.car_ahead, p.car_behind                                # who was around you before
                self.position_since = now
            elif now - self.position_since > (8 if not race else 4 if self.fighting else 2):
                gained = snap.position < self.position_said
                text = f"Good job, that's P{snap.position}." if gained else f"We've dropped to P{snap.position}."
                extra = "" if gained else "Head down." if race else drop_zone(snap)
                # Only with a name if you really swapped places, and it's not that someone else stopped.
                before, after = self.rivals[0 if gained else 1], snap.car_behind if gained else snap.car_ahead
                rival = driver_name(before)
                if race and rival and after and all(before.get(k) == after.get(k) for k in ("name", "number")):
                    swap = f"You're past {rival}." if gained else f"{start(rival)} got past you."
                    text = swap if self.fighting else f"{swap} {text}"
                calls.append(Call(text if self.fighting else f"{text} {extra}".strip(), topic="position", brief=True))
                self.position_said, self.position_since = snap.position, None
        if race:
            close = lambda g: g is not None and g < 1.0
            if close(snap.gap_behind_s) and not close(p.gap_behind_s) and snap.lap > 1 \
                    and self._once("defend", now, 90):
                name = driver_name(snap.car_behind)
                text = f"{start(name)} is right behind you." if name else "Car behind is within a second."
                calls.append(Call(f"{text} {max(0.1, snap.gap_behind_s):.1f}.", NORMAL, 5, "gaps"))
            if snap.overtake_ready and not p.overtake_ready and self._once("overtake", now, 90):
                calls.append(Call("Overtake available.", NORMAL, 4, "gaps"))
        return calls
