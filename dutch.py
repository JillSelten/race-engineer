"""The Dutch voices. They come from Piper, because Kokoro doesn't speak Dutch. Each has a file of its own, fetched when you pick it."""
import json
import logging
import unicodedata

import numpy as np

from updates import fetch

URL = "https://huggingface.co/rhasspy/piper-voices/resolve/6992629d6fdfcf57cbf19cae34e747a532a390f6/nl/"
# Where it is, the sha256 of the voice, and how much louder it has to be to match the other voices.
FILES = {
    "nm_pim": ("nl_NL/pim/medium/nl_NL-pim-medium.onnx", "1e1ed370c3b60ca734e525bdcd1f05f71b42bfb0a15693f1e89c012d72052d2a", 0.88),
    "nm_ronnie": ("nl_NL/ronnie/medium/nl_NL-ronnie-medium.onnx", "c6b69203247c9ff9aaadf59ec51147fffb16bb2c2892eb92d5b75d2f9d096622", 1.17),
    "nm_alex": ("nl_NL/alex/medium/nl_NL-alex-medium.onnx", "758fa64ec461545972fc3e509511b48849c6f3f5c821ad55c71d9741d4352bdc", 1.22),
    "nf_nathalie": ("nl_BE/nathalie/medium/nl_BE-nathalie-medium.onnx", "2f12aea027806c24a0e9fb00080d2ee4cb0954604cc74e2fcdfe40b5d1015a09", 1.93),
}


class DutchVoice:
    def __init__(self, name, folder, progress):
        path, sha256, self.louder = FILES[name]
        voice, about = folder / path.rpartition("/")[2], folder / (path.rpartition("/")[2] + ".json")
        folder.mkdir(parents=True, exist_ok=True)
        if not about.exists():
            fetch(URL + path + ".json", about, lambda percent: None)
        if not voice.exists():
            fetch(URL + path, voice, lambda percent: progress(f"Downloading the voice, {percent}%"), sha256)
        progress("Loading the voice")
        import espeakng_loader
        import onnxruntime
        from phonemizer.backend import EspeakBackend
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 4                # leave the rest of the CPU to the game
        self.model = onnxruntime.InferenceSession(str(voice), options, providers=["CPUExecutionProvider"])
        self.about = json.loads(about.read_text(encoding="utf-8"))
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
        quiet = logging.getLogger("dutch")
        quiet.setLevel(logging.ERROR)
        self.sounds = EspeakBackend("nl", preserve_punctuation=True, with_stress=True, language_switch="remove-flags", logger=quiet)

    def create(self, sentence, speed):
        """The sentence as sound, at the 24000 samples a second the other voices have."""
        numbers, style = self.about["phoneme_id_map"], self.about["inference"]
        text = [1, 0]                                   # start, and a pause between all sounds
        for sound in unicodedata.normalize("NFD", self.sounds.phonemize([sentence], strip=True)[0]):
            if sound in numbers:
                text += [*numbers[sound], 0]
        text.append(2)                                  # the end
        audio = self.model.run(None, {
            "input": np.array([text], "int64"), "input_lengths": np.array([len(text)], "int64"),
            "scales": np.array([style["noise_scale"], style["length_scale"] / speed, style["noise_w"]], "float32")})[0].squeeze()
        audio = np.pad(audio, (0, -len(audio) % 147))   # 22050 samples become 24000, so 147 become 160
        longer = len(audio) // 147 * 160
        audio = np.fft.irfft(np.fft.rfft(audio), longer) * (longer / len(audio)) * self.louder
        return np.clip(audio, -1, 1).astype("float32")
