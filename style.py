"""Learns how you drive in F1 and turns it into setup changes.

It measures clean laps, suggests at most three small changes, then compares lap times before and after.
A change that made you slower is undone and not suggested again at that track.
"""
import json
from statistics import median

# Starting points, not yet tuned against real laps. Slip angles are in degrees.
UNDERSTEER, OVERSTEER = 1.5, -0.5       # front minus rear slip angle
SPIN_RATIO, LOCK_RATIO = 0.12, 0.15
SPIN_S, LOCK_S, COAST_S = 1.5, 0.5, 2.0  # seconds per lap that are worth mentioning
MIN_LAPS = 3
SLOWER_MS = 150

# name, unit, lowest, highest. None = never changed by us, so no limit needed.
SETUP = {
    "front_wing": ("Front wing", "", 0, 50), "rear_wing": ("Rear wing", "", 0, 50),
    "diff_on_throttle": ("Differential on throttle", "%", 10, 100),
    "diff_off_throttle": ("Differential off throttle", "%", 10, 100),
    "engine_braking": ("Engine braking", "%", None, None),
    "front_camber": ("Front camber", "°", None, None), "rear_camber": ("Rear camber", "°", None, None),
    "front_toe": ("Front toe", "°", None, None), "rear_toe": ("Rear toe", "°", None, None),
    "front_suspension": ("Front suspension", "", None, None), "rear_suspension": ("Rear suspension", "", None, None),
    "front_anti_roll_bar": ("Front anti-roll bar", "", 1, 21), "rear_anti_roll_bar": ("Rear anti-roll bar", "", 1, 21),
    "front_ride_height": ("Front ride height", "", None, None), "rear_ride_height": ("Rear ride height", "", None, None),
    "brake_pressure": ("Brake pressure", "%", 80, 100), "brake_bias": ("Front brake bias", "%", 50, 70),
    "front_right_pressure": ("Front right tyre", " psi", None, None),
    "front_left_pressure": ("Front left tyre", " psi", None, None),
    "rear_right_pressure": ("Rear right tyre", " psi", None, None),
    "rear_left_pressure": ("Rear left tyre", " psi", None, None),
}

# The same habit needs different hands (or fingers) to fix.
LOCK_TIP = {"wheel": "Brake hard at first, then ease off as you turn in.",
            "controller": "Pull the brake trigger hard at first, then ease off as you turn in.",
            "keyboard": "Let go of the brake key before you turn in."}
SPIN_TIP = {"wheel": "Squeeze the throttle and shift up a little earlier out of slow corners.",
            "controller": "Pull the throttle trigger slowly and shift up a little earlier out of slow corners.",
            "keyboard": "Tap the throttle key and shift up a little earlier out of slow corners."}

# For each problem, changes to try in order.
FIXES = {
    "lockups": [("brake_pressure", -2, "Your front tyres lock when you hit the brakes."),
                ("brake_bias", -1, "Your front tyres lock, so move some braking to the rear.")],
    "wheelspin": [("diff_on_throttle", -5, "Your rear tyres spin when you get on the throttle."),
                  ("rear_anti_roll_bar", -1, "A softer rear helps you put the power down.")],
    "understeer_entry": [("diff_off_throttle", -5, "The car doesn't want to turn in for you."),
                         ("front_anti_roll_bar", -1, "A softer front gives you more bite on turn-in.")],
    "understeer_mid": [("front_wing", 1, "The front slides wide in the middle of corners."),
                       ("front_anti_roll_bar", -1, "A softer front holds on better mid-corner.")],
    "understeer_exit": [("diff_on_throttle", -5, "The car pushes wide as you accelerate out."),
                        ("front_wing", 1, "More front grip keeps you off the exit kerb.")],
    "oversteer_entry": [("diff_off_throttle", 5, "The rear steps out as you brake and turn in."),
                        ("brake_bias", 1, "Braking more at the front keeps the rear settled.")],
    "oversteer_mid": [("rear_anti_roll_bar", -1, "The rear slides in the middle of corners."),
                      ("front_wing", -1, "Less front grip balances the loose rear.")],
    "oversteer_exit": [("diff_on_throttle", -5, "The rear steps out as you accelerate."),
                       ("rear_anti_roll_bar", -1, "A softer rear is calmer on the way out.")],
}


def measure(samples):
    """Turn one lap of samples into numbers that describe the driving."""
    total = dict.fromkeys(("brake", "trail", "coast", "spin", "lock"), 0.0)
    slip = {phase: [0.0, 0.0] for phase in ("entry", "mid", "exit")}      # weighted sum, time
    throttle_ramps, brake_ramps = [], []
    throttle_from = brake_from = None
    front_sum = corner_time = 0.0
    for prev, s in zip(samples, samples[1:]):
        dt = min(max(s.t - prev.t, 0.0), 1.0)
        turning = s.steer > 0.1 and s.speed > 60
        if s.brake > 0.05:
            total["brake"] += dt
            total["trail"] += dt if s.steer > 0.1 else 0
        if s.throttle < 0.05 and s.brake < 0.05 and s.speed > 80:
            total["coast"] += dt
        if s.throttle > 0.3 and s.rear_ratio > SPIN_RATIO and s.speed > 60:
            total["spin"] += dt
        if s.brake > 0.2 and s.front_ratio > LOCK_RATIO and s.speed > 60:
            total["lock"] += dt
        if turning:
            phase = "entry" if s.brake > 0.05 else "exit" if s.throttle > 0.5 else "mid"
            slip[phase][0] += (s.front_slip - s.rear_slip) * dt
            slip[phase][1] += dt
            front_sum += s.front_slip * dt
            corner_time += dt
        # How long it takes to go from lifting to full throttle, and from nothing to hard braking.
        if s.throttle < 0.1:
            throttle_from = s.t
        elif s.throttle > 0.95 and throttle_from is not None:
            throttle_ramps.append(s.t - throttle_from)
            throttle_from = None
        if s.brake < 0.05:
            brake_from = s.t
        elif s.brake > 0.8 and brake_from is not None:
            brake_ramps.append(s.t - brake_from)
            brake_from = None
    # Outside this range the slip data isn't what we think it is, so don't judge balance from it.
    sane = corner_time > 5 and 0.5 < front_sum / corner_time < 20
    out = {
        "trail_share": total["trail"] / total["brake"] if total["brake"] else 0.0,
        "coast_s": total["coast"], "spin_s": total["spin"], "lock_s": total["lock"],
        "throttle_ramp_s": median(throttle_ramps) if throttle_ramps else None,
        "brake_ramp_s": median(brake_ramps) if brake_ramps else None,
    }
    for phase, (weighted, seconds) in slip.items():
        out["balance_" + phase] = weighted / seconds if sane and seconds > 0.5 else None
    return {k: round(v, 3) if v is not None else None for k, v in out.items()}


class Style:
    def __init__(self, path=None):
        self.path = path
        self.laps, self.rejected = [], []
        if path and path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.laps, self.rejected = saved["laps"], saved["rejected"]
            except (ValueError, KeyError) as e:
                print(f"[style] Couldn't read {path.name}, starting fresh: {e!r}")
        self.prev, self.samples, self.clean = None, [], False
        self.track = self.laps[-1]["track"] if self.laps else None

    # ---- collecting laps

    def feed(self, s):
        """Take one sample. Returns True when a clean lap was added."""
        p, added = self.prev, False
        self.track = s.track
        if p is None or s.uid != p.uid or s.lap not in (p.lap, p.lap + 1):
            # Joined part-way, or jumped back. A time trial starts with a run-up, so its first lap is a real one.
            self.samples, self.clean = [], s.session == "time trial" and s.fraction < 0.03
        elif s.lap == p.lap + 1:
            added = self._finish(p, s.last_lap_ms)
            self.samples, self.clean = [], True
        elif s.fraction < p.fraction - 0.01:
            # Went back. From the start line that's a whole new lap, from anywhere else a flashback.
            self.samples, self.clean = [], s.fraction < 0.03
        elif s.fraction > p.fraction + 0.05:            # started over, and put down further along
            self.samples, self.clean = [], False
        if not s.usable:
            self.clean = False
        self.samples.append(s)
        self.prev = s
        return added

    def _finish(self, last, ms):
        if not self.clean or ms <= 0 or len(self.samples) < 50 or last.fraction < 0.97:
            return False
        times = [lap["ms"] for lap in self.laps if lap["track"] == last.track and lap["tyre"] == last.tyre]
        if times and ms > min(times) * 1.07:                # a spin or a cool-down lap
            return False
        self.laps.append({"track": last.track, "tyre": last.tyre, "ms": ms, "setup": last.setup,
                          **measure(self.samples)})
        self.laps = self.laps[-80:]
        self._learn()
        self._save()
        return True

    def _save(self):
        if self.path:
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps({"laps": self.laps, "rejected": self.rejected}), encoding="utf-8")
            part.replace(self.path)

    # ---- did the last setup change help?

    def _stints(self):
        """Laps at this track grouped by setup, oldest first."""
        stints = []
        for lap in self.laps:
            if lap["track"] != self.track:
                continue
            key = (lap["setup"], lap["tyre"])
            if not stints or stints[-1][0] != key:
                stints.append((key, []))
            stints[-1][1].append(lap)
        return [laps for _, laps in stints]

    def _last_change(self):
        """(time difference in ms, setup before, setup after), or None if we can't compare yet."""
        stints = self._stints()
        if len(stints) < 2 or min(len(stints[-1]), len(stints[-2])) < 2:
            return None
        before, after = stints[-2], stints[-1]
        if before[0]["tyre"] != after[0]["tyre"] or not before[0]["setup"] or not after[0]["setup"]:
            return None
        diff = median(l["ms"] for l in after[-5:]) - median(l["ms"] for l in before[-5:])
        return diff, before[0]["setup"], after[0]["setup"]

    def _learn(self):
        change = self._last_change()
        if change and change[0] > SLOWER_MS:
            _, before, after = change
            for name in SETUP:
                if after.get(name) != before.get(name):
                    bad = [self.track, name, 1 if after[name] > before[name] else -1]
                    if bad not in self.rejected:
                        self.rejected.append(bad)

    # ---- advice

    def report(self, device="wheel"):
        stints = self._stints()
        laps = stints[-1][-5:] if stints else []
        setup = (self.prev.setup if self.prev and self.prev.track == self.track else None) \
            or (laps[-1]["setup"] if laps else None)
        if laps and setup != laps[-1]["setup"]:
            laps = []                                       # setup just changed, wait for new laps
        out = {"track": self.track, "laps": len(laps), "needed": MIN_LAPS, "traits": [], "balance": [],
               "tips": [], "changes": [], "verdict": "", "sheet": [], "drives_with": device}

        # Style is about the driver, so it can use recent laps from any track or setup.
        recent = self.laps[-8:]
        if len(recent) >= MIN_LAPS:
            out["traits"], out["tips"] = self._traits(recent, device), self._tips(recent, device)
        change = self._last_change() if laps else None
        if change:
            diff = change[0] / 1000
            out["verdict"] = (f"Your last setup change made you {abs(diff):.2f} seconds a lap "
                              f"{'slower' if diff > 0 else 'faster'}." if abs(diff) >= 0.05
                              else "Your last setup change made no real difference.")
        if len(laps) >= MIN_LAPS or (change and change[0] > SLOWER_MS):
            now = {k: self._average(laps, k) for k in laps[0] if k.startswith("balance_")}
            out["balance"] = [{"phase": name, "value": now["balance_" + key], "text": self._feel(now["balance_" + key])}
                              for key, name in (("entry", "Turning in"), ("mid", "Mid-corner"), ("exit", "Getting out"))
                              if now["balance_" + key] is not None]
            if setup:
                out["changes"] = self._undo(change) if change and change[0] > SLOWER_MS else self._fixes(laps, setup)
        if setup:
            new = {c["key"]: c["to"] for c in out["changes"]}
            out["sheet"] = [{"key": k, "name": SETUP[k][0], "unit": SETUP[k][1], "value": setup[k], "new": new.get(k)}
                            for k in SETUP]
        return out

    @staticmethod
    def _average(laps, key):
        values = [lap[key] for lap in laps if lap.get(key) is not None]
        return round(median(values), 2) if values else None

    @staticmethod
    def _feel(value):
        return "Understeer" if value > UNDERSTEER else "Oversteer" if value < OVERSTEER else "Balanced"

    def _traits(self, laps, device):
        scale = lambda v, low, high: max(0.0, min(1.0, (v - low) / (high - low)))
        throttle, brake = self._average(laps, "throttle_ramp_s"), self._average(laps, "brake_ramp_s")
        traits = [{"name": "Corner entry", "low": "Brakes in a straight line", "high": "Brakes into the corner",
                   "value": scale(self._average(laps, "trail_share"), 0, 0.6)}]
        if device == "keyboard":                            # a key is on or off, so the rest says nothing about you
            return traits
        if brake is not None:
            traits.append({"name": "Braking", "low": "Gentle", "high": "Sharp", "value": scale(-brake, -0.6, -0.1)})
        if throttle is not None:
            traits.append({"name": "Throttle", "low": "Patient", "high": "Aggressive",
                           "value": scale(-throttle, -2.0, -0.4)})
        return traits

    def _tips(self, laps, device):
        coast, spin, lock = (self._average(laps, k) for k in ("coast_s", "spin_s", "lock_s"))
        tips = []
        if lock > LOCK_S:
            tips.append(f"You lock the fronts for {lock:.1f} seconds a lap. {LOCK_TIP[device]}")
        if spin > SPIN_S:
            tips.append(f"You spin the rears for {spin:.1f} seconds a lap. {SPIN_TIP[device]}")
        if coast > COAST_S:
            tips.append(f"You roll without throttle or brake for {coast:.1f} seconds a lap. "
                        "Brake a bit later, then go straight back to the throttle.")
        return tips

    def _fixes(self, laps, setup):
        problems = {}                                       # name -> how far past the limit
        for name, key, limit in (("lockups", "lock_s", LOCK_S), ("wheelspin", "spin_s", SPIN_S)):
            value = self._average(laps, key)
            if value > limit:
                problems[name] = value / limit
        for phase in ("entry", "mid", "exit"):
            value = self._average(laps, "balance_" + phase)
            if value is not None and value > UNDERSTEER:
                problems["understeer_" + phase] = value / UNDERSTEER
            elif value is not None and value < OVERSTEER:
                problems["oversteer_" + phase] = value / OVERSTEER
        changes, used = [], set()
        for problem in sorted(problems, key=problems.get, reverse=True):
            for key, step, why in FIXES[problem]:
                low, high = SETUP[key][2:]
                target = max(low, min(high, setup[key] + step))
                if key in used or target == setup[key] or [self.track, key, 1 if step > 0 else -1] in self.rejected:
                    continue
                used.add(key)
                changes.append({"key": key, "name": SETUP[key][0], "unit": SETUP[key][1],
                                "from": setup[key], "to": target, "why": why})
                break
        return changes[:3]

    @staticmethod
    def _undo(change):
        _, before, after = change
        return [{"key": k, "name": SETUP[k][0], "unit": SETUP[k][1], "from": after[k], "to": before[k],
                 "why": "You were quicker before this change, so put it back."}
                for k in SETUP if after[k] != before[k]]


def summary(report):
    """One spoken answer to "what should I change?"."""
    if report["changes"]:
        parts = [f"{c['name']} from {c['from']:g} to {c['to']:g}" for c in report["changes"]]
        return " ".join(filter(None, [report["verdict"], "Try " + ", ".join(parts) + "."]))
    if report["laps"] < report["needed"]:
        left = report["needed"] - report["laps"]
        return f"I need {left} more clean {'lap' if left == 1 else 'laps'} with this setup before I change anything."
    return " ".join(filter(None, [report["verdict"], "The setup suits you. I'd leave it alone."]))
