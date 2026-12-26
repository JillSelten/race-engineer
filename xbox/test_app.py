"""Runs the installed app against the PC's real radio, and records what comes out of the speaker. For GitHub's build machine, see xbox.yml.

python test_app.py <package family name> <folder for the pictures>"""
import ctypes
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import psutil
import sounddevice as sd
from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).parent.parent))
from station import RATE, Beacon, Station, wav_header

FAMILY, PICTURES = sys.argv[1], Path(sys.argv[2])
PORT = 8720
user = ctypes.windll.user32
station, on, players = Station(), False, []


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/radio" or not on:
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        players.append(self.client_address)
        print(f"  {self.client_address[0]} listens")
        try:
            self.wfile.write(wav_header())
            station.play(self.wfile.write, lambda: on, 0.5)
        finally:
            players.pop()

    def log_message(self, *_):
        pass


class Recorder:
    def __init__(self):
        self.parts, self.start = [], None
        api = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        device = next(i for i, d in enumerate(sd.query_devices()) if d["hostapi"] == api and d["max_input_channels"] and "CABLE" in d["name"])
        self.rate = int(sd.query_devices(device)["default_samplerate"])
        self.stream = sd.InputStream(device=device, samplerate=self.rate, channels=2, callback=self.take, latency="low")
        self.stream.start()

    def take(self, data, *_):
        if self.start is None:
            self.start = time.monotonic() - len(data) / self.rate
        self.parts.append(data[:, 0].copy())

    def sound(self):
        return np.concatenate(self.parts)


def chirp(rate):
    """Half a second that is easy to find back."""
    t = np.arange(int(0.5 * rate)) / rate
    return 0.6 * np.sin(2 * np.pi * (500 * t + 2500 * t * t)) * np.hanning(len(t))


def find(sound, start, rate, sent):
    """How long after it was sent does the chirp come out, and how much does it look like the original (1 = the same)?"""
    want, a = chirp(rate), max(0, int((sent - start - 0.2) * rate))
    part = sound[a:a + int(3.2 * rate)]
    if len(part) < len(want):
        return None, 0.0
    size = 2 ** int(np.ceil(np.log2(len(part) + len(want))))
    match = np.fft.irfft(np.fft.rfft(part, size) * np.conj(np.fft.rfft(want, size)), size)[:len(part) - len(want) + 1]
    power = np.cumsum(np.concatenate([[0], part ** 2]))
    energy = np.sqrt(np.maximum(power[len(want):] - power[:-len(want)], 1e-9) * (want ** 2).sum())
    best = int(np.argmax(np.abs(match) / energy))
    return (a + best) / rate - (sent - start), float(np.abs(match[best]) / energy[best])


def window():
    return user.FindWindowW("ApplicationFrameWindow", "Race Engineer Radio")


def press(*keys):
    for key in keys:
        user.keybd_event(key, 0, 0, 0)
        user.keybd_event(key, 0, 2, 0)
        time.sleep(0.4)


def picture(name):
    PICTURES.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab().save(PICTURES / f"{name}.png")


def wait(what, seconds, condition):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return print(f"  {what}: after {seconds - end + time.monotonic():.1f} s")
        time.sleep(0.1)
    problems.append(f"{what}: not within {seconds} s")


def chirps(name, many, every=2.5):
    for _ in range(many):
        sent.append((name, time.monotonic()))
        station.put(chirp(RATE))
        time.sleep(every)


def app():
    return next((p for p in psutil.process_iter(["name"]) if p.info["name"] == "RaceEngineerRadio.exe"), None)


problems, sent = [], []
recorder = Recorder()
subprocess.run(["explorer", f"shell:AppsFolder\\{FAMILY}!App"])
wait("window", 40, window)
time.sleep(9)
picture("1-no-pc")

print("the message without a PC")
press(0x0D)
time.sleep(1.6)
picture("2-test-message")
time.sleep(4)
press(0x0D)
heard = np.abs(recorder.sound()[-6 * recorder.rate:]).max()
print(f"  loudest {heard:.2f}")
if heard < 0.1:
    problems.append("the test message made no sound")

print("the PC is there, but its radio is off")
server = ThreadingHTTPServer(("0.0.0.0", PORT), Answer)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
beacon = Beacon("0.0.0.0", PORT)
time.sleep(7)
picture("3-radio-off")

print("the radio goes on")
on = True
wait("the app finds the PC and listens", 20, lambda: players)
time.sleep(3)
chirps("on the screen", 5)
threading.Timer(0.9, picture, ["4-listening"]).start()
chirps("on the screen", 1)

print("under a game")
user.ShowWindow(window(), 6)
chirps("in the background", 18)
p = app()
if p:
    m = p.memory_full_info()
    print(f"  memory in the background: {m.uss / 2**20:.0f} MB of its own, {m.rss / 2**20:.0f} MB with shared parts")
    if m.uss > 110 * 2 ** 20:
        problems.append("too much memory for an Xbox")
else:
    problems.append("the app is gone")

print("the PC app closes and opens again, still under the game")
on = False
time.sleep(1)
server.shutdown(), server.server_close(), beacon.close()
time.sleep(20)
on = True
server = ThreadingHTTPServer(("0.0.0.0", PORT), Answer)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
beacon = Beacon("0.0.0.0", PORT)
wait("it listens again", 25, lambda: players)
time.sleep(3)
chirps("after the PC came back", 6)

print("back on the screen")
user.ShowWindow(window(), 9)
time.sleep(3)
picture("5-back")
press(0x09, 0x0D)                   # tab to "Type the address", and open it
time.sleep(1)
picture("6-typing")
chirps("after coming back", 3)
time.sleep(2)

recorder.stream.stop()
sound = recorder.sound()
print(f"recorded {len(sound) / recorder.rate:.0f} s, loudest {np.abs(sound).max():.2f}")
for name in dict.fromkeys(n for n, _ in sent):
    found = [find(sound, recorder.start, recorder.rate, at) for n, at in sent if n == name]
    good = [late for late, same in found if same > 0.8]
    print(f"{name}: heard {len(good)} of {len(found)}, " + (f"{min(good):.2f} to {max(good):.2f} s later" if good else "nothing"))
    if len(good) < len(found) or max(good) > 1.5:
        problems.append(f"{name}: {[(late and round(late, 2), round(same, 2)) for late, same in found]}")
print("\n".join(["PROBLEMS"] + problems) if problems else "ALL GOOD")
sys.exit(bool(problems))
