"""Answers the driver's questions: with Claude if it's signed in, otherwise from simple built-in rules."""
import json
import re
from collections import deque
from dataclasses import asdict

import anthropic

from engineer import lap_time
from language import ENGLISH_NAMES, GAME_PHRASES, keywords, plain, translate
from style import summary

SYSTEM = """You are a race engineer on the radio to a driver who is driving right now in a racing sim.
Your answer is read aloud, so reply in one or two short spoken sentences, with no lists, symbols or markdown.
Lead with the answer, and make a clear call when asked for a decision.
Use only the telemetry given with the question. If it doesn't contain the answer, say so briefly; never invent a number.
Wheel values are ordered front left, front right, rear left, rear right. Wear is percent worn.
You can only talk. You cannot change tyres, setup or anything else in the game, so never say you have done so.
"driving" describes how this driver drives and the setup changes already worked out for them. When asked about setup,
handling or going faster, use those changes and tips rather than making up your own values.
The question comes from speech recognition, so read past small mishearings."""


def telemetry_for_ai(snap, strategy, style):
    data = {k: v for k, v in asdict(snap).items() if v not in (None, "", {}) and k != "session_id"}
    for key in ("wear", "tyre_temp"):
        data[key] = [round(v, 1) for v in data[key]]
    data["fuel"] = round(data["fuel"], 1)
    data["lap_fraction"] = round(data["lap_fraction"], 2)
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
        return "I can't change tyres in Assetto Corsa. Pick them in the pit menu when you stop."
    return f"I can't set that myself. Tell the game: {GAME_PHRASES['en'][found[0]]}."


def local_answer(question, snap, plan, style):
    words = set(re.findall(r"[a-z]+", question.lower()))
    has = lambda *options: bool(words & set(options))
    togo, margin = plan.get("laps_to_go"), plan.get("fuel_margin_laps")
    if has("setup", "handling", "understeer", "oversteer", "balance"):
        return summary(style) if snap.game == "F1" else "I can only work on setups in F1."
    if has("faster", "quicker", "improve", "style", "driving"):
        if snap.game != "F1":
            return style["review"]
        return style["tips"][0] if style["tips"] else summary(style)
    if has("losing", "lose", "lost", "gain", "gained", "corner", "corners", "brake", "braking", "throttle", "coach"):
        return style["review"]
    if has("fuel", "petrol", "gas"):
        if "laps_of_fuel" not in plan:
            return f"{snap.fuel:.1f} {snap.fuel_unit} in the tank. I need a full lap to work out the range."
        text = f"Fuel for {plan['laps_of_fuel']:.1f} laps"
        if margin is None:
            return text + "."
        return text + (f", {margin:.1f} more than we need." if margin >= 0
                       else f", {-margin:.1f} short. Lift and coast.")
    if has("box", "pit", "stop", "strategy"):
        left = plan.get("laps_until_tyres_worn_out")
        if left is None:
            return f"Worst tyre is {max(snap.wear):.0f} percent worn. I need more laps to plan the stop."
        if togo is not None and left >= togo:
            return "Tyres should make it to the end. No stop needed for wear."
        return f"Tyres have about {int(left)} laps left. Box before then."
    if has("tyre", "tyres", "tire", "tires", "wear", "rubber"):
        return (f"Worst tyre is {max(snap.wear):.0f} percent worn, hottest is {max(snap.tyre_temp):.0f} degrees."
                + (f" {plan['wear_per_lap']:.1f} percent a lap." if "wear_per_lap" in plan else ""))
    if has("gap", "ahead", "behind", "front", "gaps"):
        if snap.game != "F1":
            return "Assetto Corsa doesn't give me gaps."
        ahead = f"{snap.gap_ahead_s:.1f} to the car ahead" if snap.gap_ahead_s else "Nobody ahead"
        behind = f"{snap.gap_behind_s:.1f} to the car behind" if snap.gap_behind_s else "nobody behind"
        return f"{ahead}, {behind}."
    if has("damage", "wing", "broken"):
        return "We have damage: " + ", ".join(snap.damage) + "." if snap.damage else "No damage, car looks good."
    if has("weather", "rain", "wet"):
        if snap.rain_in_min is not None:
            return f"Rain expected in about {snap.rain_in_min} minutes."
        return f"It's {snap.weather}, no rain forecast." if snap.weather else "I don't get weather data here."
    if has("position", "place", "where", "p"):
        return f"P{snap.position} of {snap.cars}."
    if has("lap", "laps", "long", "left", "remaining"):
        if has("last", "time", "pace") and not has("left", "remaining"):
            return f"Last lap was {lap_time(snap.last_lap_ms)}." if snap.last_lap_ms > 0 else "No lap time yet."
        return f"{togo:.0f} laps to go." if togo is not None else f"Lap {snap.lap}."
    return "Say again? I can do fuel, tyres, gaps, pit stops, damage, weather, position, laps, corners and setup."
