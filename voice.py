"""Radio: speaks with a natural neural voice (Kokoro), listens with Whisper. Both run on this PC."""
import ctypes
import itertools
import queue
import re
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

from language import ENGLISH_NAMES, spoken

RATE = 16000
MODEL_DIR = Path.home() / ".cache" / "race-engineer"
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
VOICES = {"bm_george": "George, British", "bm_daniel": "Daniel, British", "bm_fable": "Fable, British",
          "bm_lewis": "Lewis, British", "bf_emma": "Emma, British", "bf_isabella": "Isabella, British",
          "am_michael": "Michael, American", "am_fenrir": "Fenrir, American", "am_puck": "Puck, American",
          "af_heart": "Heart, American", "af_bella": "Bella, American",
          "em_alex": "Alex", "ef_dora": "Dora", "ff_siwis": "Siwis", "im_nicola": "Nicola", "if_sara": "Sara",
          "pm_alex": "Alex", "pf_dora": "Dora"}
# The first letter of a voice says what it speaks: (our language, the name the voice model uses).
SPEAKS = {"b": ("en", "en-gb"), "a": ("en", "en-us"), "e": ("es", "es"), "f": ("fr", "fr-fr"), "i": ("it", "it"),
          "p": ("pt", "pt-br")}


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
        target = MODEL_DIR / name
        if target.exists():
            continue
        part = target.with_suffix(".part")
        with urllib.request.urlopen(MODEL_URL + name, timeout=30) as src, open(part, "wb") as out:
            total, got = int(src.headers["Content-Length"]), 0
            while chunk := src.read(1 << 20):
                out.write(chunk)
                got += len(chunk)
                progress(f"Downloading the voice, {100 * got // total}%")
        if got != total:
            raise OSError("The voice download was cut off. Restart the app to try again.")
        part.replace(target)


class Speaker:
    def __init__(self, settings, on_say):
        self.settings, self.on_say = settings, on_say
        self.queue, self.order = queue.PriorityQueue(), itertools.count()
        self.hold = threading.Event()               # set while the driver is talking
        self.speaking = False
        self.status = "Loading the voice"           # empty once ready
        self.kokoro = None
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text, priority=1, ttl=12.0):
        self.queue.put((priority, next(self.order), time.monotonic() + ttl, text))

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

    def _run(self):
        self._load()
        while True:
            _, _, expires, text = self.queue.get()
            while self.hold.is_set():
                time.sleep(0.05)
            if time.monotonic() <= expires:
                self.on_say(text)
                if self.kokoro and self.settings["volume"] > 0:
                    self.speaking = True
                    try:
                        self._play(text)
                    except Exception as e:
                        print(f"[voice] {e!r}")
                        self.status = f"Couldn't play sound. {e}"
                    self.speaking = False
            self.queue.task_done()

    def synthesize(self, sentence):
        voice = self.settings["name"]
        return self.kokoro.create(sentence, voice=voice, speed=self.settings["speed"], lang=SPEAKS[voice[0]][1])

    def _play(self, text):
        """Play the first sentence while the next one is still being generated."""
        import sounddevice as sd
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
        with sd.OutputStream(samplerate=24000, channels=1, dtype="float32",
                             device=_device(self.settings["output"], "output")) as out:
            while (item := ready.get()) is not None:
                if isinstance(item, Exception):
                    raise item
                audio = np.concatenate([item[0], np.zeros(3600, "float32")]) * self.settings["volume"]
                for i in range(0, len(audio), 1200):
                    if self.hold.is_set():          # driver started talking, so stop
                        return
                    out.write(audio[i:i + 1200].astype("float32").reshape(-1, 1))
        self.status = ""


HINTS = {"en": "Race engineer radio: fuel, tyres, gap, box, pit stop, setup, DRS, ERS, safety car.",
         "es": "Radio de carreras: combustible, neumáticos blandos, distancia, box, reglajes, curva, safety car.",
         "fr": "Radio de course : carburant, pneus tendres, écart, box, réglages, virage, safety car.",
         "it": "Radio di gara: carburante, gomme morbide, distacco, box, assetto, curva, safety car.",
         "pt": "Rádio de corrida: combustível, pneus macios, distância, box, acerto, curva, safety car."}


class Ears:
    """Speech recognition for one language. The first use of a language may download its model."""

    def __init__(self, models, language):
        from faster_whisper import WhisperModel
        self.language = language
        self.model = WhisperModel(models["en" if language == "en" else "other"], device="cpu", compute_type="int8",
                                  cpu_threads=4)

    def transcribe(self, audio):
        segments, _ = self.model.transcribe(audio, language=self.language, beam_size=1, vad_filter=True,
                                            initial_prompt=HINTS[self.language])
        return " ".join(s.text.strip() for s in segments).strip()


def record_while(pressed, microphone="", max_seconds=15):
    import sounddevice as sd
    chunks = []
    with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", device=_device(microphone, "input"),
                        callback=lambda data, *_: chunks.append(data.copy())):
        end = time.monotonic() + max_seconds
        while pressed() and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.15)                            # catch the last syllable
    return np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, "float32")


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


def _joy_buttons(device):
    info = _JoyInfo(size=ctypes.sizeof(_JoyInfo), flags=0x80)
    return info.buttons if _winmm.joyGetPosEx(device, ctypes.byref(info)) == 0 else 0


def _key_down(code):
    return bool(_user32.GetAsyncKeyState(code) & 0x8000)


def _parse(binding):
    kind, *numbers = binding.split(":")
    numbers = [int(n) for n in numbers]
    if (kind, len(numbers)) not in (("key", 1), ("wheel", 2)):
        raise ValueError(f"Bad push_to_talk value: {binding!r}")
    return kind, numbers


def binding_down(binding):
    """'key:163' (Windows virtual key code) or 'wheel:0:5' (device, button)."""
    kind, n = _parse(binding)
    return _key_down(n[0]) if kind == "key" else bool(_joy_buttons(n[0]) >> n[1] & 1)


def binding_name(binding):
    kind, n = _parse(binding)
    if kind == "wheel":
        return f"Wheel button {n[1] + 1}"
    code = n[0]
    if 48 <= code <= 57 or 65 <= code <= 90:
        return chr(code)
    if 96 <= code <= 105:
        return f"Numpad {code - 96}"
    if 112 <= code <= 135:
        return f"F{code - 111}"
    return _KEY_NAMES.get(code, f"Key {code}")


def learn_binding(timeout=10):
    """Wait for a key or wheel button and return its binding string. None on Esc or timeout."""
    keys = [c for c in range(8, 255) if c not in (16, 17, 18)]   # skip generic shift/ctrl/alt
    time.sleep(0.4)                                              # ignore the key that opened this
    resting = {d: _joy_buttons(d) for d in range(16)}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for d, before in resting.items():
            new = _joy_buttons(d) & ~before
            if new:
                return f"wheel:{d}:{(new & -new).bit_length() - 1}"
        for c in keys:
            if _key_down(c):
                return None if c == 27 else f"key:{c}"
        time.sleep(0.02)
    return None
