"""Radio: speaks with a natural neural voice (Kokoro, or Piper for Dutch), listens with Whisper. All of it runs on this PC."""
import ctypes
import itertools
import math
import queue
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from dutch import DutchVoice
from language import QUESTIONS, command, spoken
from pads import DPAD, Pads
from station import Muted, Station
from updates import fetch

RATE = 16000
MODEL_DIR = Path.home() / ".cache" / "race-engineer"
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
VOICES = {"bm_george": "George, British", "bm_daniel": "Daniel, British", "bm_fable": "Fable, British",
          "bm_lewis": "Lewis, British", "bf_emma": "Emma, British", "bf_isabella": "Isabella, British",
          "am_michael": "Michael, American", "am_fenrir": "Fenrir, American", "am_puck": "Puck, American",
          "af_heart": "Heart, American", "af_bella": "Bella, American",
          "em_alex": "Alex", "ef_dora": "Dora", "ff_siwis": "Siwis", "im_nicola": "Nicola", "if_sara": "Sara",
          "pm_alex": "Alex", "pf_dora": "Dora",
          "nm_pim": "Pim", "nm_ronnie": "Ronnie", "nm_alex": "Alex", "nf_nathalie": "Nathalie, Flemish"}
# The first letter of a voice says what it speaks: (our language, the name the voice model uses).
SPEAKS = {"b": ("en", "en-gb"), "a": ("en", "en-us"), "e": ("es", "es"), "f": ("fr", "fr-fr"), "i": ("it", "it"),
          "p": ("pt", "pt-br"), "n": ("nl", None)}


RADIO = {"off": "None", "beep": "A beep before each message", "radio": "A beep and a team radio tone"}
VOICE_RATE = 24000


def _note(pitch, seconds=0.06):
    t = np.arange(int(seconds * VOICE_RATE)) / VOICE_RATE
    return 0.12 * np.sin(2 * np.pi * pitch * t) * np.minimum(1, np.minimum(t, t[::-1]) / 0.008)     # soft edges, no clicks


BEEP = np.concatenate([_note(880), _note(1320), np.zeros(1900)]).astype("float32")


def radio_tone(audio):
    """Make a clean voice sound like a team radio: no deep or high tones, and a little grit."""
    pitch = np.maximum(np.fft.rfftfreq(len(audio), 1 / VOICE_RATE), 1)
    keep = 1 / (1 + (320 / pitch) ** 6) / (1 + (pitch / 3600) ** 8)
    thin = np.fft.irfft(np.fft.rfft(audio) * keep, len(audio))
    loudest = float(np.abs(audio).max()) or 1.0
    return (loudest * np.tanh(1.8 * thin / (float(np.abs(thin).max()) or 1.0)) / np.tanh(1.8)).astype("float32")


def voices_for(language):
    return [v for v in VOICES if SPEAKS[v[0]][0] == language]


def sound_devices():
    """(speakers, microphones) by name, as Windows shows them."""
    import sounddevice as sd
    api = next((a for a in sd.query_hostapis() if a["name"] == "Windows DirectSound"), None)
    found = [sd.query_devices(i) for i in (api["devices"] if api else [])]
    usable = lambda kind: [d["name"] for d in found if d[f"max_{kind}_channels"] and not d["name"].startswith("Primary Sound")]
    return usable("output"), usable("input")


def _device(name, kind):
    """The device number for a saved name. None means the Windows default, also if it was unplugged."""
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if name and d["name"] == name and d[f"max_{kind}_channels"] \
                and sd.query_hostapis(d["hostapi"])["name"] == "Windows DirectSound":
            return i
    return None


def _download(progress):
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        if not (MODEL_DIR / name).exists():
            fetch(MODEL_URL + name, MODEL_DIR / name, lambda percent: progress(f"Downloading the voice, {percent}%"))


class Speaker:
    def __init__(self, settings, on_say):
        self.settings, self.on_say = settings, on_say
        self.queue, self.order = queue.PriorityQueue(), itertools.count()
        self.hold = threading.Event()               # set while the driver is talking
        self.speaking = False
        self.status = "Loading the voice"           # empty once ready
        self.kokoro, self.dutch, self.next_try = None, {}, 0.0
        self.shouts, self.ready, self.due = [], {}, None      # short calls, their sound, and the one to say right now
        self.making = threading.Lock()              # one sentence at a time
        self.station = Station()                    # for an Xbox or a phone, always at full volume
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text, priority=1, ttl=12.0):
        self.queue.put((priority, next(self.order), time.monotonic() + ttl, text))

    def shout(self, text):
        """For what can't wait, like a car beside you. It cuts in on a longer sentence, and is dropped if it's a second late.

        Only for texts in self.shouts, because those are made beforehand."""
        self.due = time.monotonic() + 1, text
        self.queue.put((-1, next(self.order), 0, None))      # wakes it up if nothing is being said

    def _shout(self, out):
        due, self.due = self.due, None
        if due and time.monotonic() <= due[0] and not self.hold.is_set():
            audio = self.ready.get(self._key(due[1]))
            if audio is not None:
                self._write(out, np.concatenate([audio, np.zeros(2400, "float32")]))

    def _key(self, text):
        return self.settings["name"], self.settings["speed"], text

    def _heard(self):
        return self.settings["volume"] > 0 or bool(self.station.listeners)

    def _write(self, out, audio):
        self.station.put(audio)
        out.write((audio * self.settings["volume"]).astype("float32").reshape(-1, 1))

    def _open(self):
        if self.settings["volume"] == 0:
            return Muted()
        import sounddevice as sd
        return sd.OutputStream(samplerate=VOICE_RATE, channels=1, dtype="float32", device=_device(self.settings["output"], "output"))

    def _set_status(self, text):
        self.status = text

    def _load(self):
        try:
            _download(self._set_status)
            self.status = "Loading the voice"
            import onnxruntime
            from kokoro_onnx import Kokoro
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 4        # leave the rest of the CPU to the game
            session = onnxruntime.InferenceSession(str(MODEL_DIR / MODEL_FILES[0]), options,
                                                   providers=["CPUExecutionProvider"])
            self.kokoro = Kokoro.from_session(session, str(MODEL_DIR / MODEL_FILES[1]))
            self.status = ""
        except Exception as e:
            print(f"[voice] {e!r}")
            self.status = f"No voice, showing text only. {e}"

    def _can_speak(self):
        """Is the chosen voice there? A Dutch one is only fetched when it's chosen."""
        name = self.settings["name"]
        if SPEAKS[name[0]][0] != "nl":
            return self.kokoro is not None
        if name not in self.dutch and time.monotonic() > self.next_try:
            try:
                self.dutch[name] = DutchVoice(name, MODEL_DIR, self._set_status)
                self.status = ""
            except Exception as e:
                print(f"[voice] {name} {e!r}")
                self.status = f"No Dutch voice yet, showing text only. {e}"
                self.next_try = time.monotonic() + 60
        return name in self.dutch

    def _run(self):
        self._load()
        while True:
            ready = self._can_speak()
            missing = next((t for t in self.shouts if self._key(t) not in self.ready), None) if ready else None
            try:
                _, _, expires, text = self.queue.get(timeout=0.01 if missing else 0.5)
            except queue.Empty:
                if missing:                             # nothing to say, so get the next short call ready
                    self.ready[self._key(missing)] = self._prepare(missing)
                continue
            while text and self.hold.is_set():
                time.sleep(0.05)
            if not text:
                if self.due and ready and self._heard():
                    try:
                        with self._open() as out:
                            self._shout(out)
                    except Exception as e:
                        print(f"[voice] {e!r}")
            elif time.monotonic() <= expires:
                self.on_say(text)
                if self._can_speak() and self._heard():
                    self.speaking = True
                    try:
                        self._play(text)
                    except Exception as e:
                        print(f"[voice] {e!r}")
                        self.status = f"Couldn't play sound. {e}"
                    self.speaking = False
            self.queue.task_done()

    def synthesize(self, sentence):
        voice, speed = self.settings["name"], self.settings["speed"]
        with self.making:
            if SPEAKS[voice[0]][0] == "nl":
                return self.dutch[voice].create(sentence, speed), VOICE_RATE
            return self.kokoro.create(sentence, voice=voice, speed=speed, lang=SPEAKS[voice[0]][1])

    def _prepare(self, text):
        try:
            return self.synthesize(text)[0]
        except Exception as e:
            print(f"[voice] {text} {e!r}")
            return None

    def _play(self, text):
        """Play the first sentence while the next one is still being generated."""
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", spoken(text, SPEAKS[self.settings["name"][0]][0])) if s]
        ready = queue.Queue()

        def generate():
            try:
                for sentence in sentences:
                    ready.put(self.synthesize(sentence))
            except Exception as e:
                ready.put(e)
            ready.put(None)

        threading.Thread(target=generate, daemon=True).start()
        style = self.settings["radio"]
        lead = BEEP if style != "off" else np.zeros(0, "float32")
        with self._open() as out:
            while True:
                try:
                    item = ready.get(timeout=0.02)
                except queue.Empty:
                    self._shout(out)
                    continue
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                voice = radio_tone(item[0]) if style == "radio" else item[0]
                audio = np.concatenate([lead, voice, np.zeros(3600, "float32")])
                quiet, waited = 0.15 * float(np.abs(audio).max()), 0
                lead = lead[:0]                         # only before the first sentence
                for i in range(0, len(audio), 1200):
                    if self.hold.is_set():          # driver started talking, so stop
                        return
                    if self.due:                    # cut in between two words, or anyway after a quarter of a second
                        waited += 1
                        if waited > 5 or np.abs(audio[i:i + 1200]).max() < quiet:
                            self._shout(out)
                            waited = 0
                    self._write(out, audio[i:i + 1200])
        self.status = ""


HINTS = {"en": "Race engineer radio: fuel, tyres, gap, box, pit stop, setup, DRS, ERS, safety car.",
         "es": "Radio de carreras: combustible, neumáticos blandos, distancia, box, reglajes, curva, safety car.",
         "fr": "Radio de course : carburant, pneus tendres, écart, box, réglages, virage, safety car.",
         "it": "Radio di gara: carburante, gomme morbide, distacco, box, assetto, curva, safety car.",
         "pt": "Rádio de corrida: combustível, pneus macios, distância, box, acerto, curva, safety car.",
         "nl": "Racing-radio: brandstof, softs, banden, afstand, box, pitstop, afstelling, bocht, safety car."}


class Ears:
    """Speech recognition for one language. The first use of a language may download its model."""

    def __init__(self, models, language):
        from faster_whisper import WhisperModel
        self.language = language
        self.model = WhisperModel(models["en" if language == "en" else "other"], device="cpu", compute_type="int8",
                                  cpu_threads=4)
        from faster_whisper.tokenizer import Tokenizer
        words = Tokenizer(self.model.hf_tokenizer, self.model.model.is_multilingual, task="transcribe", language=language)
        self.questions, self.start = QUESTIONS[language], list(words.sot_sequence)
        self.ids = [words.encode(" " + q) for q in self.questions]
        # What it would answer to a bit of noise. Without this the shortest and most common words always win.
        noise = np.random.default_rng(1).normal(0, 0.02, 5 * RATE).astype("float32")
        self.usual = (self._fit(noise[:RATE]) + self._fit(noise[RATE:3 * RATE])) / 2

    def transcribe(self, audio):
        segments, _ = self.model.transcribe(audio, language=self.language, beam_size=1, vad_filter=True,
                                            initial_prompt=HINTS[self.language])
        return " ".join(s.text.strip() for s in segments).strip()


    def _fit(self, audio):
        """How likely is each of the known questions, as what is said here?"""
        from ctranslate2 import StorageView
        from faster_whisper.audio import pad_or_trim
        sound, most = self.model.feature_extractor(audio), self.model.feature_extractor.nb_max_frames
        frames = min(sound.shape[-1], most) // 2
        heard, out = np.array(self.model.encode(pad_or_trim(sound, most)))[:, :frames + 200], []
        for i in range(0, len(self.ids), 8):            # it crashes with all of them at once
            some = self.ids[i:i + 8]
            many = StorageView.from_array(np.ascontiguousarray(np.repeat(heard, len(some), 0)))
            out += [sum(math.log(max(p, 1e-9)) for p in fit.text_token_probs) for fit in self.model.model.align(many, self.start, some, frames)]
        return np.array(out)

    def guess(self, audio):
        """The known question that sounds the most like this, or an empty text if none of them does."""
        fit = self._fit(audio) - 0.7 * self.usual
        enough = [2 if command(q, self.language) == "quiet" else -5 for q in self.questions]        # don't go quiet by mistake
        best = int(np.where(fit > enough, fit, -np.inf).argmax())
        return self.questions[best] if fit[best] > enough[best] else ""


class Microphone:
    """Opening one can take a third of a second, and by then the first word is gone. So while you drive it stays open,
    but only the last moment is remembered until you hold the talk button."""
    BEFORE = 0.4

    def __init__(self):
        self.stream = self.name = None
        self.heard, self.keep, self.next_try = deque(), False, 0.0

    def _open(self, name):
        import sounddevice as sd
        self.heard.clear()
        self.name = name
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", device=_device(name, "input"), callback=self._hear)
        self.stream.start()

    def _hear(self, data, *_):
        self.heard.append(data[:, 0].copy())
        while not self.keep and sum(map(len, self.heard)) - len(self.heard[0]) > self.BEFORE * RATE:
            self.heard.popleft()

    def close(self):
        stream, self.stream = self.stream, None
        if stream:
            stream.close()

    def ready(self, name, wanted):
        """Open it if it should be, close it if it shouldn't. Call this often."""
        if self.stream and (not wanted or name != self.name or not self.stream.active):
            self.close()
        if wanted and not self.stream and time.monotonic() > self.next_try:
            self.next_try = time.monotonic() + 10
            self._open(name)

    def record(self, pressed, name="", max_seconds=15):
        self.keep = True
        try:
            if not self.stream or name != self.name or not self.stream.active:
                self.close()
                self._open(name)
            end = time.monotonic() + max_seconds
            while pressed() and time.monotonic() < end:
                time.sleep(0.02)
            time.sleep(0.15)                            # catch the last syllable
            return np.concatenate(list(self.heard)) if self.heard else np.zeros(0, "float32")
        finally:
            self.keep = False


# ---------------------------------------------------------------- push-to-talk

class _JoyInfo(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in
                ("size", "flags", "x", "y", "z", "r", "u", "v", "buttons", "number", "pov", "r1", "r2")]


_user32, _winmm = ctypes.WinDLL("user32"), ctypes.WinDLL("winmm")
_user32.GetAsyncKeyState.restype = ctypes.c_short
_KEY_NAMES = {8: "Backspace", 9: "Tab", 13: "Enter", 20: "Caps Lock", 32: "Space", 33: "Page Up", 34: "Page Down",
              35: "End", 36: "Home", 37: "Left", 38: "Up", 39: "Right", 40: "Down", 45: "Insert", 46: "Delete",
              160: "Left Shift", 161: "Right Shift", 162: "Left Ctrl", 163: "Right Ctrl", 164: "Left Alt",
              165: "Right Alt"}
DEVICES = {"wheel": "Wheel", "controller": "Controller", "keyboard": "Keyboard"}
# Buttons in the order Windows numbers them, by the USB number of the maker.
_PADS = {0x045E: ("A", "B", "X", "Y", "LB", "RB", "View", "Menu", "Left stick", "Right stick"),
         0x054C: ("Square", "Cross", "Circle", "Triangle", "L1", "R1", "L2", "R2", "Create", "Options", "L3", "R3")}
_pads = Pads()


def _joy_buttons(device):
    info = _JoyInfo(size=ctypes.sizeof(_JoyInfo), flags=0xC0)      # buttons and D-pad
    if _winmm.joyGetPosEx(device, ctypes.byref(info)) != 0:
        return 0
    return info.buttons | (1 << (DPAD + info.pov // 9000) if info.pov < 36000 else 0)


def _joy_number(device):
    """The maker and product, the same number pads.py uses."""
    caps = ctypes.create_string_buffer(728)                        # JOYCAPSW, starts with the maker and the product
    known = _winmm.joyGetDevCapsW(device, caps, 728) == 0
    return int.from_bytes(caps.raw[:2], "little") << 16 | int.from_bytes(caps.raw[2:4], "little") if known else 0


def _joy_maker(device):
    return _joy_number(device) >> 16


def guess_device():
    """What this driver probably drives with, from what is plugged in."""
    info = _JoyInfo(size=ctypes.sizeof(_JoyInfo), flags=0xC0)
    makers = [_joy_maker(d) for d in range(16) if _winmm.joyGetPosEx(d, ctypes.byref(info)) == 0]
    if any(m not in _PADS for m in makers):
        return "wheel"
    return "controller" if makers else "keyboard"


def _key_down(code):
    return bool(_user32.GetAsyncKeyState(code) & 0x8000)


def _parse(binding):
    kind, *numbers = binding.split(":")
    numbers = [int(n) for n in numbers]
    if (kind, len(numbers)) not in (("key", 1), ("wheel", 2), ("pad", 2)):
        raise ValueError(f"Bad push_to_talk value: {binding!r}")
    return kind, numbers


def binding_down(binding):
    """'key:163' (Windows virtual key code), 'pad:74302054:5' (maker and product, button) or the old way, 'wheel:0:5' (device, button)."""
    kind, n = _parse(binding)
    if kind == "key":
        return _key_down(n[0])
    return bool((_joy_buttons(n[0]) if kind == "wheel" else _pads.buttons(n[0]) or 0) >> n[1] & 1)


def binding_name(binding, device="wheel"):
    kind, n = _parse(binding)
    if kind != "key":                                # a wheel or a controller
        if DPAD <= n[1] < DPAD + 4:
            return "D-pad " + ("up", "right", "down", "left")[n[1] - DPAD]
        names = _PADS.get(n[0] >> 16 if kind == "pad" else _joy_maker(n[0]), ())
        if n[1] < len(names):
            return names[n[1]] if len(names[n[1]]) > 2 else names[n[1]] + " button"
        return f"{'Controller' if names or device == 'controller' else 'Wheel'} button {n[1] + 1 if n[1] < DPAD else n[1] - 3}"
    code = n[0]
    if 48 <= code <= 57 or 65 <= code <= 90:
        return chr(code)
    if 96 <= code <= 105:
        return f"Numpad {code - 96}"
    if 112 <= code <= 135:
        return f"F{code - 111}"
    return _KEY_NAMES.get(code, f"Key {code}")


def learn_binding(device="wheel", timeout=10):
    """Wait for a key, or a wheel or controller button, and return its binding string. None on Esc or timeout."""
    keys = [c for c in range(8, 255) if c not in (16, 17, 18)]   # skip generic shift/ctrl/alt
    direct = set() if device == "keyboard" else _pads.numbers()  # starts listening to them
    time.sleep(0.4)                                              # ignore the key that opened this
    others = [] if device == "keyboard" else [d for d in range(16) if _joy_number(d) not in direct]
    held = {**{("pad", number): _pads.buttons(number) or 0 for number in direct}, **{("wheel", d): _joy_buttons(d) for d in others}}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for (kind, which), before in held.items():
            down = _joy_buttons(which) if kind == "wheel" else _pads.buttons(which) or 0
            new = down & ~before
            if new:
                return f"{kind}:{which}:{(new & -new).bit_length() - 1}"
            held[kind, which] = down                             # what you let go of counts again
        for c in keys:
            if _key_down(c):
                return None if c == 27 else f"key:{c}"
        time.sleep(0.02)
    return None
