"""Answers the driver's questions: with Claude if it's signed in, otherwise from simple built-in rules."""
import json
import math
import re
from collections import deque
from dataclasses import asdict

import anthropic

import duel
from engineer import TIMED, count, difference, drop_zone, lap_time, off_the_front, tidy
from language import ENGLISH_NAMES, GAME_PHRASES, command, keywords, plain, translate
from names import driver_name, start
from style import summary

SAY_AGAIN = "Say again? I can do fuel, tyres, gaps, pit stops, damage, weather, position, laps, corners and setup."
SYSTEM = """You are a race engineer on the radio to a driver who is driving right now in a racing sim.
Your answer is read aloud, so reply in one or two short spoken sentences, with no lists, symbols or markdown.
Lead with the answer, and make a clear call when asked for a decision.
Use only the telemetry given with the question. If it doesn't contain the answer, say so briefly; never invent a number.
Wheel values are ordered front left, front right, rear left, rear right. Wear is percent worn.
"session" says what this is. In qualifying and time trial only the lap time counts: talk about pace, sectors, position and
time left, not about fuel saving or pit strategy. "box_lap" and "box_latest" in the strategy are the game's own pit window. "record_ms" is their best lap ever at this track. Values ending in _ms are milliseconds; say them as a lap time or as seconds.
You can only talk. You cannot change tyres, setup or anything else in the game, so never say you have done so.
"missing" lists what this game doesn't share. If the question is about one of those, say this game doesn't tell you.
"driving" describes how this driver drives and the setup changes already worked out for them. When asked about setup,
handling or going faster, use those changes and tips rather than making up your own values. "drives_with" is a wheel,
controller or keyboard, so give driving tips that fit it.
In a race, "catching_car_ahead_s_per_lap" and "car_behind_catching_s_per_lap" are seconds gained every lap, below zero is lost, and
"best_corner_to_pass" counts the corners from the start line. Use them when asked whether to attack or defend.
The question comes from speech recognition, so read past small mishearings."""


def telemetry_for_ai(snap, strategy, style):
    data = {k: v for k, v in asdict(snap).items() if v not in (None, "", {}, ()) and k not in ("session_id", "clock", "place", "near") and not (v == 0 and (k.endswith("_ms") or k == "last_safe"))}
    data.pop("news", None)
    for key in ("car_ahead", "car_behind"):
        if key in data:
            data[key]["name"] = driver_name(data[key]) or "unknown"
    for key in ("wear", "tyre_temp"):
        data[key] = [round(v, 1) for v in data[key]]
    data["fuel"] = round(data["fuel"], 1)
    data["lap_fraction"] = round(data["lap_fraction"], 2)
    for key in (*snap.missing, *(k for k in ("pit_open", "pit_closes", "extra_lap") if not data[k])):
        data.pop(key, None)                                 # a zero would read as "none"
    driving = {k: v for k, v in style.items() if k != "sheet"}
    driving["setup"] = {row["name"]: row["value"] for row in style["sheet"]}
    return {**data, "strategy": strategy, "driving": driving}


class Brain:
    def __init__(self, config):
        self.config, self.cfg = config, config["ai"]
        self.history = deque(maxlen=4)
        self.client = None

    def connect(self):
        """Use Claude if this driver wants it. The first question shows whether we're signed in."""
        self.client = anthropic.Anthropic(timeout=self.cfg["timeout_s"], max_retries=1) \
            if self.config["claude"] else None

    def knows(self, question, snap, strategy, style):
        """Is there an answer to this? If not, it was probably heard wrong."""
        lang = self.config["language"]
        if snap is None or command(question, lang) not in (None, "chat") or (self.client and len(question.split()) > 3):
            return True
        return bool(tyre_request(question, snap, lang)) or local_answer(keywords(question, lang), snap, strategy, style) != SAY_AGAIN

    def answer(self, question, snap, strategy, style):
        """The answer in the driver's language."""
        lang = self.config["language"]
        if snap is None:
            return translate("I have no telemetry yet. Get out on track and I'll pick you up.", lang)
        request = tyre_request(question, snap, lang)
        if request:
            return translate(request, lang)
        if self.client:
            text = self._ask_claude(question, snap, strategy, style)
            if text:
                self.history.append((question, text))
                return text
        return translate(local_answer(keywords(question, lang), snap, strategy, style), lang)

    def _ask_claude(self, question, snap, strategy, style):
        earlier = "".join(f"Driver: {q}\nEngineer: {a}\n" for q, a in self.history)
        prompt = (f"Telemetry now:\n{json.dumps(telemetry_for_ai(snap, strategy, style))}\n\n"
                  + (f"Earlier on the radio:\n{earlier}\n" if earlier else "") + f"Driver: {question}\n\n"
                  f"Answer in {ENGLISH_NAMES[self.config['language']]}.")
        try:
            reply = self.client.beta.messages.create(
                model=self.cfg["model"], max_tokens=16000, system=SYSTEM,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                messages=[{"role": "user", "content": prompt}])
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, TypeError) as e:
            # The SDK raises TypeError when there are no credentials at all.
            print(f"[ai] Not signed in to the Claude API, using built-in answers. ({type(e).__name__})")
            self.client = None
            return None
        except anthropic.APIStatusError as e:
            print(f"[ai] Claude API error {e.status_code}: {e.message}")
            return None
        except anthropic.APIConnectionError as e:
            print(f"[ai] Couldn't reach Claude in time: {e}")
            return None
        if reply.stop_reason != "end_turn":
            print(f"[ai] No usable answer (stop reason: {reply.stop_reason})")
            return None
        return " ".join(b.text for b in reply.content if b.type == "text").strip() or None


def tyre_request(question, snap, lang="en"):
    """Reply to "change tyres to soft". The game makes the change, we only point at its command."""
    if snap.game == "F1" and any(plain(phrase) in plain(question) for phrase in GAME_PHRASES[lang].values()):
        return "Copy. That one's for the game, so check the pit menu shows it."
    question = keywords(question, lang)
    said = re.sub(r"[^a-z ]", "", question.lower()).replace("tire", "tyre")
    if re.search(r"\b(should|which|what|when|how|why|if|dont|not|is|are|do|does)\b", said) or \
            not re.search(r"\b(change|set|put|switch|fit|swap|give|want)\b", said):
        return None
    found = re.findall(r"\b(soft|medium|hard|inter|wet)(?:s|mediates?)?\b", said)
    if len(set(found)) != 1:
        return None
    if snap.game != "F1":
        return f"I can't change tyres in {snap.game}. Pick them in the pit menu when you stop."
    return f"I can't set that myself. Tell the game: {GAME_PHRASES['en'][found[0]]}."


def standing(snap, best):
    """How your best lap compares, in qualifying or time trial."""
    if best and snap.session == "qualifying":
        if snap.position == 1:
            return "You're the fastest so far."
        if text := off_the_front(snap, best):
            return text
    elif best and snap.rival_ms:
        return f"{difference(best - snap.rival_ms)} {'ahead of' if best < snap.rival_ms else 'behind'} your rival."
    elif best and 0 < snap.record_ms < best:
        return f"{difference(best - snap.record_ms)} off your personal best."
    return "I don't have a time to compare with yet."


def local_answer(question, snap, plan, style):
    words = set(re.findall(r"[a-z]+", question.lower()))
    has = lambda *options: bool(words & set(options))
    togo, margin = plan.get("laps_to_go"), plan.get("fuel_margin_laps")
    setups = snap.game == "F1" and not snap.car             # the older F1 games don't share enough for this
    if has("setup", "handling", "understeer", "oversteer", "balance"):
        return summary(style) if setups else "I can only work on setups in F1 24 and F1 25."
    if has("faster", "quicker", "improve", "style", "driving"):
        if not setups:
            return style["review"]
        return style["tips"][0] if style["tips"] else summary(style)
    if has("attack", "attacking", "overtake", "overtaking", "pass", "defend", "defending"):
        return duel.answer(snap, plan)
    if has("losing", "lose", "lost", "gain", "gained", "corner", "corners", "brake", "braking", "throttle", "coach"):
        return style["review"]
    if has("record", "pb") or (has("best") and has("lap", "laps", "time")):
        text = f"Best lap is {lap_time(plan['best_lap_ms'])}." if "best_lap_ms" in plan else "No lap time yet."
        return text + (f" Your personal best here is {lap_time(snap.record_ms)}." if snap.record_ms else "")
    if snap.session == "time trial" and has("fuel", "petrol", "gas"):
        return "Fuel doesn't matter in time trial."
    if snap.session in TIMED and has("box", "pit", "stop", "strategy"):
        return "There's no stop to plan in this session."
    if "box_lap" in plan and has("box", "pit", "stop", "strategy", "window"):
        first, last = plan["box_lap"], plan["box_latest"]
        text = "The pit window is open. Box this lap, box, box." if snap.lap >= first else \
            f"The plan is to box on lap {first}, lap {last} at the latest." if last > first else f"The plan is to box on lap {first}."
        return text + (f" You'd come out around P{snap.pit_rejoin}." if snap.pit_rejoin else "")
    if snap.pit_open and has("box", "pit", "stop", "strategy", "window"):
        return "The pit window is open." + (f" You can stop until lap {snap.pit_closes}." if snap.pit_closes else "")
    if "gaps" not in snap.missing and snap.session in TIMED and has("gap", "gaps", "ahead", "behind", "front", "pole", "rival"):
        return standing(snap, plan.get("best_lap_ms"))
    if snap.session in ("practice", "qualifying") and snap.time_left_s > 0 and has("left", "remaining", "long"):
        return f"{snap.time_left_s / 60:.0f} minutes left." if snap.time_left_s >= 120 else f"{count(round(snap.time_left_s), 'second')} left."
    if has("fuel", "petrol", "gas"):
        if "fuel" in snap.missing:
            return f"{snap.game} doesn't tell me how much fuel you have."
        if "laps_of_fuel" not in plan:
            return f"{snap.fuel:.1f} {snap.fuel_unit} in the tank. I need a full lap to work out the range."
        text = f"Fuel for {count(plan['laps_of_fuel'], 'lap')}"
        if margin is None:
            return text + "."
        if abs(margin) < 0.05:
            return text + ", just enough."
        return text + (f", {tidy(margin)} more than we need." if margin > 0
                       else f", {tidy(-margin)} short. Lift and coast.")
    if "wear" in snap.missing and has("box", "pit", "stop", "strategy", "window", "tyre", "tyres", "tire", "tires", "wear", "rubber"):
        hottest = max(snap.tyre_temp)
        return f"{snap.game} doesn't tell me how worn the tyres are." + (f" The hottest tyre is {hottest:.0f} degrees." if hottest > 0 else "")
    if has("box", "pit", "stop", "strategy", "window"):
        left = plan.get("laps_until_tyres_worn_out")
        if left is None:
            return f"Worst tyre is {max(snap.wear):.0f} percent worn. I need more laps to plan the stop."
        if togo is not None and left >= togo:
            return "Tyres should make it to the end. No stop needed for wear."
        if left < 1:
            return "Tyres have less than a lap left. Box this lap, box, box."
        return f"Tyres have about {count(int(left), 'lap')} left. Box before then."
    if has("tyre", "tyres", "tire", "tires", "wear", "rubber"):
        return (f"Worst tyre is {max(snap.wear):.0f} percent worn, hottest is {max(snap.tyre_temp):.0f} degrees."
                + (f" {plan['wear_per_lap']:.1f} percent a lap." if "wear_per_lap" in plan else ""))
    if has("gap", "ahead", "behind", "front", "gaps"):
        if "gaps" in snap.missing:
            return f"{snap.game} doesn't give me gaps."
        said = []
        for side, gap, car in ("ahead", snap.gap_ahead_s, snap.car_ahead), ("behind", snap.gap_behind_s, snap.car_behind):
            name = driver_name(car)
            said.append(f"Nobody {side}." if not gap else f"{start(name)} is {gap:.1f} seconds {side}." if name
                        else f"{gap:.1f} to the car {side}.")
        return " ".join(said)
    if has("damage", "wing", "broken"):
        if "damage" in snap.missing:
            return f"{snap.game} doesn't tell me about damage."
        return "We have damage: " + ", ".join(snap.damage) + "." if snap.damage else "No damage, car looks good."
    if has("weather", "rain", "wet"):
        if snap.rain_in_min is not None:
            return f"Rain expected in about {count(snap.rain_in_min, 'minute')}." if snap.rain_in_min \
                else "Rain expected very soon."
        if snap.weather and "forecast" in snap.missing:
            return f"It's {snap.weather} right now. {snap.game} doesn't give me a forecast."
        return f"It's {snap.weather}, no rain forecast." if snap.weather else "I don't get weather data here."
    if has("position", "place", "where", "p"):
        if not snap.position:
            return "I don't know your position here."
        return f"P{snap.position} of {snap.cars}. {drop_zone(snap)}".strip() if snap.cars else f"You're P{snap.position}."
    if has("lap", "laps", "long", "left", "remaining"):
        if has("last", "time", "pace") and not has("left", "remaining"):
            return f"Last lap was {lap_time(snap.last_lap_ms)}." if snap.last_lap_ms > 0 else "No lap time yet."
        if snap.finished:
            return "Chequered flag."
        if togo is None:
            return f"Lap {snap.lap}."
        left = math.ceil(togo - 0.01)                   # counts the lap you're on, like the calls at the line
        return f"{left} laps to go." if left > 1 else "Last lap."
    if has("start"):
        return f"Your reaction at the start was {plan['reaction_s']:.2f} seconds." if "reaction_s" in plan else "I didn't see your start."
    if has("radio"):
        return "Loud and clear."
    return SAY_AGAIN
