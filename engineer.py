"""Decides what the engineer says without being asked, and works out fuel and tyre strategy."""
import math
from collections import deque
from dataclasses import dataclass
from statistics import median

URGENT, NORMAL, CHAT = 0, 1, 2
TOPICS = {"laps": "Lap times and laps to go", "position": "Places won and lost", "gaps": "Cars close to you",
          "fuel": "Fuel", "tyres": "Tyres", "weather": "Weather", "flags": "Flags and safety cars",
          "damage": "Damage and penalties", "setup": "Setup ideas and race review"}


@dataclass
class Call:
    text: str
    priority: int = NORMAL
    ttl: float = 12.0        # seconds before it's too old to be worth saying
    topic: str = ""          # one of TOPICS, or empty for things that are always said


def lap_time(ms):
    minutes, rest = divmod(round(ms / 100), 600)
    return f"{minutes}:{rest / 10:04.1f}" if minutes else f"{rest / 10:.1f}"


class Engineer:
    def __init__(self, config):
        self.cfg = config
        self.reset(None)

    def reset(self, snap):
        self.session_id = snap.session_id if snap else None
        self.prev = None
        self.best = None
        self.burn, self.wear_rate = deque(maxlen=5), deque(maxlen=5)
        self.lap_times = deque(maxlen=5)
        # A lap only counts for averages if we saw it from the start line.
        self.lap_start = None
        self.lap_clean = False
        self.report_at = None
        self.position_said = snap.position if snap else 0
        self.position_since = None
        self.said = {}

    # ---- strategy numbers, also handed to the AI

    def limits(self, snap):
        return self.cfg["tyre_wear"]["f1" if snap.game == "F1" else "assetto_corsa"]

    def laps_to_go(self, snap):
        """Laps left from this exact point on track, or None outside a race."""
        if snap.session != "race":
            return None
        if snap.total_laps:
            return max(0.0, snap.total_laps - snap.lap + 1 - snap.lap_fraction)
        if snap.time_left_s and self.lap_times:
            pace = median(self.lap_times) / 1000
            return math.ceil(snap.lap_fraction + snap.time_left_s / pace) - snap.lap_fraction
        return None

    def strategy(self, snap):
        out = {"laps_to_go": self.laps_to_go(snap)}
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

    def update(self, snap, now):
        p = self.prev
        # New session, or a flashback / restart took us back in time.
        if snap.session_id != self.session_id or (p and snap.lap < p.lap):
            self.reset(snap)
            p = None
        if p is None:
            self.prev = snap
            at_line = snap.lap_fraction < 0.05 or snap.lap_fraction > 0.95
            self.lap_start, self.lap_clean = snap, at_line and not snap.in_pit
            self.report_at = None
            return [Call(f"Radio check. {snap.session.capitalize()} at {snap.track}. I'm with you.", CHAT)]

        calls = []
        if snap.in_pit or snap.fuel > p.fuel + 0.5:
            self.lap_clean = False
        if max(snap.wear) < max(p.wear) - 1:        # fresh tyres
            self.wear_rate.clear()
            for key in ("wear_warn", "wear_box", "plan_box"):
                self.said.pop(key, None)
        if snap.lap > p.lap:
            self._lap_done(snap, now)

        calls += self._incidents(snap, p, now)
        if not snap.finished:
            if self.report_at and now >= self.report_at:
                self.report_at = None
                calls += self._lap_report(snap, now)
            calls += self._racing(snap, p, now)
        self.prev = snap
        return calls

    def _lap_done(self, snap, now):
        start = self.lap_start
        if self.lap_clean and snap.lap == start.lap + 1:
            used = start.fuel - snap.fuel
            worn = max(b - a for a, b in zip(start.wear, snap.wear))
            if used > 0.01 and not snap.safety_car:
                self.burn.append(used)
            if worn > 0.001 and not snap.safety_car:
                self.wear_rate.append(worn)
        self.report_clean = self.lap_clean
        self.lap_start, self.lap_clean = snap, not snap.in_pit
        self.report_at = now + 1.0                  # let the game publish the new lap time and gaps

    def _lap_report(self, snap, now):
        parts, plan = [], self.strategy(snap)
        ms = snap.last_lap_ms
        if ms > 0:
            if self.report_clean:
                self.lap_times.append(ms)
            is_best = self.report_clean and (self.best is None or ms < self.best)
            improved = is_best and self.best is not None
            if is_best:
                self.best = ms
            if (snap.lap - 1) % self.cfg["lap_report_every"] == 0 or improved:
                parts.append(f"Nice, {lap_time(ms)}, that's your best so far" if improved
                             else f"That was a {lap_time(ms)}")
        if snap.session == "race":
            if snap.position:
                parts.append(f"You're P{snap.position}")
            gaps = [f"{snap.gap_ahead_s:.1f} to the car ahead"] if snap.gap_ahead_s else []
            gaps += [f"{snap.gap_behind_s:.1f} to the one behind"] if snap.gap_behind_s else []
            if gaps:
                parts.append(", ".join(gaps))
        calls = [Call(". ".join(parts) + ".", topic="laps")] if parts else []

        togo = plan.get("laps_to_go")
        if togo is not None:
            left = math.ceil(togo - 0.01)
            if left == 1 and self._once("last_lap", now):
                calls.append(Call("Last lap. Bring it home.", topic="laps"))
            elif left in (3, 5, 10) and self._once(f"left{left}", now):
                calls.append(Call(f"{left} laps to go.", topic="laps"))
            margin = plan.get("fuel_margin_laps")
            if len(self.burn) < 2:                  # one lap is too little to raise an alarm on
                margin = None
            if margin is not None and margin < 0 and self._once("fuel_short", now, 180):
                calls.append(Call(f"Fuel is short by {abs(margin):.1f} laps. Lift and coast.", URGENT, topic="fuel"))
            elif margin is not None and margin > 1.5 and left <= 10 and self._once("fuel_rich", now):
                calls.append(Call(f"Fuel is good, {margin:.1f} laps in hand. You can push.", topic="fuel"))
            tyres = plan.get("laps_until_tyres_worn_out")
            if tyres is not None and len(self.wear_rate) >= 2 and 0 < tyres < togo - 1 and tyres <= 5 \
                    and self._once("plan_box", now):
                calls.append(Call(f"Tyres have about {math.floor(tyres)} laps left in them. Plan to box soon.",
                                  topic="tyres"))
        elif plan.get("laps_of_fuel", 99) < 2 and self._once("fuel_low", now, 180):
            calls.append(Call("Fuel for less than two laps. Come in soon.", URGENT, topic="fuel"))
        return calls

    def _incidents(self, snap, p, now):
        calls = []
        if snap.finished and not p.finished:
            place = f" P{snap.position}." if snap.session == "race" and snap.position else ""
            calls.append(Call(f"Chequered flag.{place} Good job.", URGENT))
        if snap.safety_car != p.safety_car:
            if snap.safety_car:
                text = f"{snap.safety_car.capitalize()}, {snap.safety_car}. Mind your delta."
                togo = self.laps_to_go(snap)
                if togo and togo > 5 and max(snap.wear) > self.limits(snap)["warn"] * 0.6:
                    text += " This could be a cheap stop. Consider boxing."
                calls.append(Call(text, URGENT, topic="flags"))
            elif p.safety_car:
                calls.append(Call(f"{p.safety_car.capitalize()} ending. Get ready to go.", URGENT, topic="flags"))
        if snap.flag != p.flag and snap.flag and self._once("flag_" + snap.flag, now, 15):
            text = {"yellow": "Yellow flag, be careful.", "blue": "Blue flag, let them by.",
                    "black": "Black flag. We're out of this one.", "penalty": "We have a penalty."}.get(snap.flag)
            if text:
                calls.append(Call(text, URGENT, 5, "flags"))
        if snap.penalties_s > p.penalties_s:
            calls.append(Call(f"Penalty. {snap.penalties_s} seconds in total.", URGENT, topic="damage"))
        if snap.game == "F1" and snap.warnings > p.warnings and snap.session == "race":
            calls.append(Call(f"Track limits. That's {snap.warnings} warnings.", topic="damage"))
        step = 10 if snap.game == "F1" else 15
        hurt = [part for part, value in snap.damage.items() if value >= p.damage.get(part, 0) + step
                or ("fault" in part and part not in p.damage)]
        if hurt:
            fault = lambda part: part if "fault" in part else part + " damage"
            calls.append(Call(f"We have {' and '.join(fault(h) for h in hurt)}.", URGENT, topic="damage"))
        return calls

    def _racing(self, snap, p, now):
        calls, limits = [], self.limits(snap)
        wear = max(snap.wear)
        togo = self.laps_to_go(snap)
        if not snap.in_pit and (togo is None or togo > 1):
            if wear >= limits["box"] and self._once("wear_box", now):
                self._once("wear_warn", now)
                calls.append(Call("Tyres are finished. Box this lap, box, box.", URGENT, topic="tyres"))
            elif wear >= limits["warn"] and self._once("wear_warn", now):
                corner = ("front left", "front right", "rear left", "rear right")[snap.wear.index(wear)]
                calls.append(Call(f"Tyres are getting worn, {corner} is the worst at {wear:.0f} percent.",
                                  topic="tyres"))
        if max(snap.tyre_temp) > limits["hot"] and not snap.in_pit and self._once("hot", now, 120):
            axle = "Fronts" if snap.tyre_temp.index(max(snap.tyre_temp)) < 2 else "Rears"
            calls.append(Call(f"{axle} are overheating. Ease off a little.", topic="tyres"))
        if snap.rain_in_min is not None and p.rain_in_min is None and self._once("rain", now, 300):
            when = f"in about {snap.rain_in_min} minutes" if snap.rain_in_min else "very soon"
            calls.append(Call(f"Rain expected {when}.", topic="weather"))
        wet_now, wet_before = "rain" in snap.weather or snap.weather == "storm", \
            "rain" in p.weather or p.weather == "storm"
        if wet_now and not wet_before and self._once("raining", now, 120):
            dry = snap.tyre in ("soft", "medium", "hard")
            calls.append(Call("It's raining." + (" Think about intermediates." if dry else ""), URGENT,
                              topic="weather"))

        if snap.session == "race" and not snap.in_pit:
            # Only announce a place once it has held for a few seconds.
            if snap.position == self.position_said or not snap.position:
                self.position_since = None
            elif self.position_since is None or snap.position != p.position:
                self.position_since = now
            elif now - self.position_since > 4:
                gained = snap.position < self.position_said
                calls.append(Call(f"Good job, that's P{snap.position}." if gained
                                  else f"We've dropped to P{snap.position}. Head down.", topic="position"))
                self.position_said, self.position_since = snap.position, None
            close = lambda g: g is not None and g < 1.0
            if close(snap.gap_behind_s) and not close(p.gap_behind_s) and snap.lap > 1 \
                    and self._once("defend", now, 90):
                calls.append(Call(f"Car behind is within a second. {snap.gap_behind_s:.1f}.", NORMAL, 5, "gaps"))
            if snap.overtake_ready and not p.overtake_ready and self._once("overtake", now, 90):
                calls.append(Call("Overtake available.", NORMAL, 4, "gaps"))
        return calls
