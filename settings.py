"""What a driver can change, and which values are allowed. config.json holds the defaults for new drivers."""
import copy
import re

from engineer import TOPICS
from games import GAMES
from language import LANGUAGES
from voice import DEVICES, RADIO, VOICES, binding_name, voices_for

RADAR = {"small": (150, 225), "normal": (200, 300), "large": (270, 405)}      # size on the screen
SHARED = ("f1_udp", "phone_server", "ai", "whisper_model")          # the same for every driver on this PC


def _one_of(*allowed):
    def check(value):
        if value not in allowed:
            raise ValueError(value)
        return value
    return check


def _between(low, high, kind=float):
    return lambda value: min(high, max(low, kind(value)))


def _button(value):
    binding_name(value)                              # raises when it isn't a real binding
    return value


def _switch(value):
    if not isinstance(value, bool):
        raise ValueError(value)
    return value


def _key(value):
    """The secret part of the phone's link, or nothing yet."""
    if not re.fullmatch(r"[0-9a-f]{16}|", value):
        raise ValueError("Not a key")
    return value


def _spot(value):
    """Where the overlay or the radar is on the screen, or None for the usual place."""
    if value is None:
        return None
    x, y = value
    return [int(x), int(y)]


ALLOWED = {
    "language": _one_of(*LANGUAGES),                 # before the voice, which has to match it
    "push_to_talk": _button, "lap_report_every": _between(1, 10, int), "coaching": _one_of(0, 1, 2, 4),
    "game": _one_of(*GAMES), "console": _switch, "drive_with": _one_of(*DEVICES),
    "look": _one_of("auto", "light", "dark"), "units": _one_of("metric", "imperial"), "claude": _switch,
    "overlay": _switch, "overlay_at": _spot, "radar": _switch, "radar_at": _spot, "radar_size": _one_of(*RADAR),
    "phone": _switch, "phone_key": _key, "station": _switch,
    "voice.radio": _one_of(*RADIO),
    "voice.name": _one_of(*VOICES), "voice.speed": _between(0.7, 1.5), "voice.volume": _between(0, 1),
    "voice.output": str, "voice.input": str, "voice.ready": _switch,
    **{f"topics.{t}": _switch for t in TOPICS},
    **{f"tyre_wear.{game}.{level}": _between(1, 100) for game in ("f1", "assetto_corsa", "other") for level in ("warn", "box")},
}


def _place(cfg, name):
    *path, last = name.split(".")
    for key in path:
        cfg = cfg[key]
    return cfg, last


def change(cfg, name, value):
    """Set one value like "voice.volume". Raises ValueError or KeyError if it isn't allowed."""
    clean = ALLOWED[name](value)
    if name == "voice.name" and clean not in voices_for(cfg["language"]):
        raise ValueError(value)
    if name == "language" and clean != cfg["language"]:
        cfg["voice"]["name"] = voices_for(clean)[0]
    where, key = _place(cfg, name)
    where[key] = clean


def use(cfg, defaults, saved):
    """Fill the shared config for a driver. Changed in place, because the running parts hold on to it."""
    fresh = copy.deepcopy(defaults)
    for name in ALLOWED:
        try:
            where, key = _place(saved, name)
            change(fresh, name, where[key])
        except (KeyError, TypeError, ValueError):
            pass                                     # missing or no longer valid: keep the default
    for key, value in fresh.items():
        if isinstance(value, dict):
            cfg.setdefault(key, {}).update(value)
        else:
            cfg[key] = value


def personal(cfg):
    return {k: copy.deepcopy(v) for k, v in cfg.items() if k not in SHARED}
