"""AI race engineer for F1, Assetto Corsa and other racing games. Run: python main.py"""
import base64
import copy
import ctypes
import json
import os
import re
import socket
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

import settings
import updates
from accounts import DATA, Accounts
from brain import Brain
from coach import Coach
from duel import Duel
from engineer import NORMAL, TIMED, TOPICS, URGENT, Engineer, lap_time
from games import GAMES, sources
from language import ENGLISH_NAMES, LANGUAGES, command, translate
from names import shown_name
from phone import Phone, scan_code
from radar import Radar
from records import Records
from review import Recorder, brief, review, title
from spotter import SHOUTS, Spotter
from style import Style
from telemetry import ACSource, DriveSample, F1Source
from voice import (DEVICES, RADIO, RATE, VOICES, Ears, Microphone, Speaker, binding_down, binding_name, guess_device,
                   learn_binding, sound_devices, voices_for)

HERE = Path(__file__).parent
OVERLAY = (430, 142)        # size of the small board on top of the game
AFTER_FIGHT = "fuel", "tyres", "weather", "damage", "pit"       # what's still worth hearing once a fight is over
PREVIEW = "Radio check. Box this lap for softs, you're doing a great job."


class App:
    def __init__(self, defaults, f1, ac, accounts, others=()):
        self.defaults, self.cfg = defaults, copy.deepcopy(defaults)
        self.f1, self.accounts = f1, accounts
        self.sources = [*others, ac]                 # every game except F1, in the order to look for them
        if f1:
            f1.guests = [game for game in others if hasattr(game, "takes")]
        self.lock = threading.RLock()                # telemetry loop against signing in and out
        self.radio, self.next_id = deque(maxlen=200), 0
        self.radio_lock = threading.Lock()
        self.engineer, self.brain = Engineer(self.cfg), Brain(self.cfg)
        self.speaker = Speaker(self.cfg["voice"], lambda text: self.log("engineer", text))
        self.asking = threading.Lock()
        self.ears_status = "Getting the microphone ready"
        self.listening = self.button_held = self.typing = self.learning = False
        self.driver = self.name = None
        self.boards, self.board_moved = {}, 0
        self.spotter, self.duel = Spotter(), Duel()
        self.phone, self.next_check = Phone(self), 0.0
        self._clear()

    def _clear(self):
        """Forget the last driver. Called with nobody signed in yet."""
        self.demo_stop = None
        self.my_style = self.style = Style()         # the demo uses throwaway ones
        self.my_recorder = self.recorder = Recorder()
        self.demo_recorder, self.coach = None, Coach()
        self.titles = {}
        self.records, self.quiet, self.engineer.name = Records(), False, ""
        self.report = self._report()
        self.brief, self.review_version = brief(None), 0
        self.snap, self.plan, self.live = None, {}, False
        self.setup_told = self.finished_at = None
        self.later = {}                              # topic -> (when, what), held back during a fight
        self.engineer.reset(None)
        self.spotter.reset()
        self.duel.reset(None)
        self.brain.history.clear()
        with self.radio_lock:
            self.radio.clear()

    def start(self):
        threading.Thread(target=self.telemetry_loop, daemon=True).start()
        threading.stack_size(64 * 2 ** 20)               # understanding you takes more than the usual megabyte
        threading.Thread(target=self.listen_loop, daemon=True).start()
        threading.stack_size(0)

    def log(self, who, text):
        with self.radio_lock:
            self.next_id += 1
            self.radio.append({"id": self.next_id, "who": who, "text": text})

    # ---- drivers

    def sign_in(self, driver):
        with self.lock:
            name, saved = self.accounts.profile(driver)
            settings.use(self.cfg, self.defaults, {"drive_with": guess_device(), **saved})
            self._clear()
            folder = self.accounts.folder(driver)
            self.my_style = self.style = Style(folder / "style.json")
            self.my_recorder = self.recorder = Recorder(folder / "sessions")
            self.records = self._records(folder / "records.json")
            self.report = self._report()
            self.driver, self.name = driver, name
            first = name.split()[0]
            self.engineer.name = first if first.isalpha() else ""
        self.brain.connect()
        self.prepare_shouts()
        self.show_boards()
        self.phone.follow()

    def prepare_shouts(self):
        self.speaker.shouts = [translate(text, self.cfg["language"]) for text in SHOUTS]

    def sign_out(self):
        with self.lock:
            if self.demo_stop:
                self.demo_stop.set()
            self.driver = self.name = None
            self._clear()
        self.show_boards()
        self.phone.follow()

    def _records(self, path):
        first_time, records = not path.exists(), Records(path)
        if first_time:                               # fill it from the reviews of before there were records
            for session in filter(None, map(self.my_recorder.load, reversed(self.my_recorder.saved()))):
                for lap in session["laps"] if session["game"] == "F1" else []:
                    records.add(session, lap)
        return records

    # ---- the small board and the radar on top of the game

    def show_boards(self):
        for name in self.boards:
            self.show_board(name)

    def show_board(self, name):
        if name not in self.boards:
            return
        board, shown = self.boards[name], bool(self.driver and self.cfg[name])
        if name == "radar":
            board.show(self.cfg["radar_at"], settings.RADAR[self.cfg["radar_size"]]) if shown else board.hide()
            return
        if shown:
            import webview
            at = self.cfg[name + "_at"]
            seen = at and any(s.x <= at[0] + 40 < s.x + s.width and s.y <= at[1] + 20 < s.y + s.height for s in webview.screens)
            if not seen:                             # the first time, or that screen isn't connected any more
                screen = webview.screens[0]
                at = screen.x + (screen.width - OVERLAY[0]) // 2, screen.y + 16
            board.move(*at)
        from System import Action
        window = board.native

        def switch():
            handle, user32 = window.Handle.ToInt32(), ctypes.windll.user32
            # Out of the taskbar and Alt+Tab, and a click on it doesn't take the focus either.
            user32.SetWindowLongW(handle, -20, user32.GetWindowLongW(handle, -20) | 0x80 | 0x8000000)
            # A window that's on top takes the focus when it appears, so it's only put on top after that. Showing it behind
            # the back of the window library doesn't work: the page inside then stays empty and can't be dragged.
            window.TopMost = False
            window.Visible = shown
            window.TopMost = True
        window.Invoke(Action(switch))

    def board_at(self, name, x, y):
        before = self.cfg[name + "_at"] or (-9999, -9999)
        if name in self.boards and self.driver and self.cfg[name] and max(abs(x - before[0]), abs(y - before[1])) > 2:
            self.cfg[name + "_at"], self.board_moved = [int(x), int(y)], time.monotonic()

    def radar_picture(self):
        snap = self.snap
        live = bool(self.live and snap)
        return {"live": live, "blind": live and "radar" in snap.missing, "cars": self.spotter.cars if live else []}

    # ---- questions

    def ask(self, question):
        order = command(question, self.cfg["language"])
        if order:
            answer = self.obey(order)
            self.log("driver", question)
            self.speaker.say(answer, URGENT, ttl=30)
            return
        self.log("driver", question)
        with self.asking:
            # Take these once, the telemetry loop replaces them while we think.
            driver, snap, plan, report = self.driver, self.snap, self.plan, {**self.report, "review": self.brief}
            try:
                answer = self.brain.answer(question, snap, plan, report)
            except Exception:
                traceback.print_exc()
                answer = translate("Sorry, I lost that one. Ask me again.", self.cfg["language"])
            if driver == self.driver:
                self.speaker.say(answer, URGENT, ttl=30)

    def understand(self, ears, audio):
        """What you said, or if that makes no sense, the known question it sounds like."""
        text = ears.transcribe(audio)
        if not text or self.brain.knows(text, self.snap, self.plan, {**self.report, "review": self.brief}):
            return text
        guess = ears.guess(audio)
        print(f"[ears] {text!r} makes no sense, so probably {guess!r}" if guess else f"[ears] {text!r} makes no sense")
        return guess or text

    def obey(self, order):
        if order == "chat":
            return translate("Copy.", self.cfg["language"])
        if order == "repeat":
            with self.radio_lock:
                said = [m["text"] for m in self.radio if m["who"] == "engineer"]
            return said[-1] if said else translate("I haven't said anything yet.", self.cfg["language"])
        self.quiet = order == "quiet"
        return translate("Okay, I'll only tell you the important things." if self.quiet else "Okay, I'm back.", self.cfg["language"])

    def talk_pressed(self):
        if not self.driver or self.learning:
            return False
        return self.button_held or self.console_button() or (not self.typing and binding_down(self.cfg["push_to_talk"]))

    def console_button(self):
        """This PC can't see the controller of a console, but F1 tells when you hold the button you gave UDP Action 1."""
        since = self.f1.decoder.action_at if self.f1 and self.cfg["console"] else None
        return since is not None and time.monotonic() - since < 15      # it can get lost that you let go

    def tuned_in(self):
        """Someone put on the radio, so let them hear that it works. A player often calls twice."""
        if time.monotonic() > self.next_check:
            self.next_check = time.monotonic() + 20
            self.speaker.say(translate("Radio check. I'm with you.", self.cfg["language"]), URGENT, ttl=20)

    def listen_loop(self):
        ears = tried = None
        microphone = Microphone()
        while True:
            language = self.cfg["language"]
            if language != tried:
                ears, tried = None, language
                self.ears_status = "Getting the microphone ready" if language == "en" \
                    else f"Getting ready to understand {ENGLISH_NAMES[language]}"
                try:
                    ears = Ears(self.cfg["whisper_model"], language)
                    self.ears_status = ""
                except Exception as e:
                    traceback.print_exc()
                    self.ears_status = f"Talking is off, but you can type. {e}"
            if not ears or not self.talk_pressed():
                try:
                    microphone.ready(self.cfg["voice"]["input"], bool(ears and self.driver and self.live and self.cfg["voice"]["ready"]))
                except Exception as e:
                    print(f"[microphone] {e}")       # you hear about it when you press the button
                time.sleep(0.02)
                continue
            self.speaker.hold.set()
            self.listening, text = True, ""
            try:
                audio = microphone.record(self.talk_pressed, self.cfg["voice"]["input"])
                self.listening = False
                text = self.understand(ears, audio) if len(audio) > RATE * 0.4 else ""
                self.ears_status = ""
            except Exception as e:
                traceback.print_exc()
                self.ears_status = f"Microphone problem. {e}"
                time.sleep(1)
            finally:
                self.listening = False
                self.speaker.hold.clear()
            if text:
                threading.Thread(target=self.ask, args=(text,), daemon=True).start()

    # ---- telemetry

    def telemetry_loop(self):
        while True:
            try:
                with self.lock:
                    self.tick()
            except Exception:
                traceback.print_exc()
                time.sleep(1)
            time.sleep(0.05)

    def poll(self):
        """(snapshot, new lap points) from the chosen game."""
        game = "f1" if self.demo_stop else self.cfg["game"]
        snap, points = None, []
        if self.f1:
            self.f1.listen("0.0.0.0" if self.cfg["console"] and self.driver else self.cfg["f1_udp"]["host"])
            snap = self.f1.poll()                    # always read, so old packets don't pile up
            points = list(self.f1.decoder.samples)
            self.f1.decoder.samples.clear()
        if game not in ("auto", "f1") or not self.driver:
            snap, points = None, []
        for source in self.sources:
            # Gran Turismo listens on the network, so only when it's chosen. Assetto Corsa and Competizione
            # look the same from the outside, so choosing either one finds both.
            wanted = game == source.id or (game == "auto" and source.id != "gt7") or {game, source.id} == {"ac", "acc"}
            if self.driver and wanted and not snap:
                snap = source.poll()
                points += source.samples
            else:
                source.stop()
            source.samples.clear()
        return snap, points

    def tick(self):
        snap, points = self.poll()
        self.live = snap is not None
        if self.demo_stop and self.demo_stop.is_set() and not snap:
            self.demo_stop, self.style, self.recorder = None, self.my_style, self.my_recorder
            self.report, self.snap, self.plan = self._report(), None, {}
            self.brief = self._brief()
        shout = self.spotter.update(snap) if snap else self.spotter.reset()
        if shout and self.cfg["topics"]["spotter"]:      # also when your engineer has to be quiet
            self.speaker.shout(translate(shout, self.cfg["language"]))
        if snap:
            self.engineer.watch_fight(snap, self.spotter.tight, time.monotonic())
            for text, ttl, short in self.duel.update(snap, any(self.spotter.told) or self.engineer.holding, self.engineer.box_lap == snap.lap, self.engineer.laps_to_go(snap)):
                self.call(text, NORMAL, ttl, "duel", short)
        for p in points:
            if self.recorder.feed(p):
                if self.recorder is self.my_recorder and self.recorder.session["track"]:     # no name, no record
                    self.records.add(self.recorder.session, self.recorder.session["laps"][-1], snap.car if snap else "")
                self.review_version += 1
                self.duel.learn(self.recorder.session)
                self.brief = self._brief()
                self.call(self.coach.lap_done(self.recorder.session, self.cfg["coaching"]), NORMAL, 12)
            self.call(self.coach.feed(p, self.engineer.fighting or self.duel.busy), NORMAL, 4)
            if p.session in TIMED:
                self.call(self.coach.split(p), NORMAL, 4, "laps")
            if isinstance(p, DriveSample):
                self.learn_style(p)
        if snap:
            now = time.monotonic()
            if not self.demo_stop and snap.track:    # F1 only shares your record in time trial, the other games never do
                snap.record_ms = snap.record_ms or self.records.best(snap.game, snap.track, snap.car)
            for call in self.engineer.update(snap, now):
                self.call(call.text, call.priority, call.ttl, call.topic, call.brief)
            self.after_fight(now)
            self.snap, self.plan = snap, {**self.engineer.strategy(snap), **self.duel.facts()}
            self.announce_review(snap, now)

    def _report(self):
        return self.style.report(self.cfg["drive_with"])

    def _brief(self):
        return brief(self.recorder.session, mph=self.cfg["units"] == "imperial")

    def call(self, text, priority, ttl, topic="", brief=False):
        if not text or (topic and not self.cfg["topics"][topic]) or (priority != URGENT and self.quiet):
            return
        if self.engineer.fighting and not brief and (priority != URGENT or topic == "fuel"):
            if topic in AFTER_FIGHT:
                self.later[topic] = time.monotonic(), text
            return
        self.speaker.say(translate(text, self.cfg["language"]), priority, ttl)

    def after_fight(self, now):
        """Say what was held back, once it's calm or if the fight takes too long."""
        if self.later and (not self.engineer.fighting or now - min(when for when, _ in self.later.values()) > 45):
            for _, text in self.later.values():
                self.speaker.say(translate(text, self.cfg["language"]), NORMAL, 20)
            self.later = {}

    def learn_style(self, sample):
        before = self.style.prev
        if self.style.feed(sample) or before is None or before.setup != sample.setup or before.track != sample.track:
            self.report = self._report()
            changes = [(c["key"], c["to"]) for c in self.report["changes"]]
            if changes and changes != self.setup_told and sample.session in ("practice", "time trial"):
                self.call("I've got a setup idea for you. Have a look when you're back in the garage.",
                          NORMAL, 30, "setup")
            if changes:
                self.setup_told = changes

    def announce_review(self, snap, now):
        """A few seconds after the flag, say where the time went. Once per session."""
        if not snap.finished:
            self.finished_at = None
        elif self.finished_at is None:
            self.finished_at = now
        elif self.finished_at and now - self.finished_at > 3:
            self.finished_at = 0                     # done
            if self.recorder.session and len(self.recorder.session["laps"]) > 1:
                ready = "Your race review is ready." if snap.session == "race" else "Your review is ready."
                self.call(f"{ready} {self.brief}", NORMAL, 60, "setup")

    def demo(self, on, kind="race"):
        from sim import run_qualifying, run_race
        with self.lock:
            if on and self.driver and not self.demo_stop and not self.live and self.f1:
                stop, port = threading.Event(), self.f1.sock.getsockname()[1]
                self.demo_stop, self.style = stop, Style()
                self.demo_recorder = self.recorder = Recorder(demo=True)
                self.report = self._report()

                def race():
                    try:
                        (run_qualifying if kind == "qualifying" else run_race)(port, stop)
                    finally:
                        stop.set()
                threading.Thread(target=race, daemon=True).start()
            elif not on and self.demo_stop:
                self.demo_stop.set()

    # ---- reviews

    def reviews(self):
        """Every session that can be looked at, newest first, as (id, title)."""
        now = [r.session for r in (self.demo_recorder, self.my_recorder) if r and r.session and r.session["laps"]]
        known = {s["id"]: title(s) for s in now}
        for session_id in self.my_recorder.saved():
            if session_id not in known:
                if session_id not in self.titles:
                    session = self.my_recorder.load(session_id)
                    self.titles[session_id] = title(session) if session else None
                if self.titles[session_id]:
                    known[session_id] = self.titles[session_id]
        return sorted(known.items(), reverse=True)

    def session(self, session_id):
        for r in (self.demo_recorder, self.my_recorder):
            session = r.load(session_id) if r else None
            if session:
                return {**session, "laps": list(session["laps"])}
        return None

    def open_review(self, session_id, choice):
        session = self.session(session_id)
        return review(session, choice, self.cfg["units"] == "imperial") if session else None


def my_address():
    """What this PC is called on the network at home, for a console to send to. Nothing is sent to find out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return ""


class Api:
    """What the window can call. Names starting with _ are not exposed to it."""

    def __init__(self, app, problem=""):
        self._saving = threading.Lock()
        self._app, self._problem = app, problem
        self._window = self._update = self._updating = None

    # ---- signing in

    def drivers(self):
        return self._app.accounts.list()

    def guess_device(self):
        return guess_device()

    def create_driver(self, name, password, remember, device="wheel"):
        start = settings.personal(self._app.defaults)
        try:
            settings.change(start, "drive_with", device)
            driver = self._app.accounts.create(str(name), str(password), start)
        except ValueError as e:
            return str(e)
        return self._enter(driver, remember)

    def sign_in(self, driver, password, remember):
        try:
            if not self._app.accounts.check(driver, str(password)):
                return "That password isn't right. Try again."
        except (ValueError, OSError, KeyError) as e:
            print(f"[accounts] {e!r}")
            return "I can't open this driver's files."
        return self._enter(driver, remember)

    def _enter(self, driver, remember):
        self._app.sign_in(driver)
        self._app.accounts.remember(driver if remember else None)
        return ""

    def sign_out(self):
        self._app.accounts.remember(None)
        self._app.sign_out()

    # ---- live

    def state(self, since):
        app, s = self._app, self._app.snap
        problem = self._problem or (app.f1.decoder.problem if app.f1 else "") or next((s.problem for s in app.sources if s.problem), "")
        game = app.cfg["game"]
        quiet = 'Your engineer is quiet. Say "talk to me" to hear everything again.' if app.quiet else ""
        blind = f"The radar stays empty, because {s.game} doesn't share where the other cars are." \
            if s and app.live and app.driver and app.cfg["radar"] and "radar" in s.missing else ""
        out = {"driver": app.name, "updating": self._updating,
               "notices": [n for n in (problem, app.speaker.status, app.ears_status, quiet, blind) if n]}
        if app.board_moved and time.monotonic() - app.board_moved > 1:
            app.board_moved = 0
            self._save()
        if not app.driver:
            return out
        race = None
        if s:
            limits = app.engineer.limits(s)
            hot = (lambda c: c * 9 / 5 + 32) if app.cfg["units"] == "imperial" else (lambda c: c)
            race = {
                "game": s.game, "track": s.track, "session": s.session, "lap": s.lap, "total_laps": s.total_laps,
                "position": s.position, "cars": s.cars,
                "ahead": s.gap_ahead_s, "ahead_name": shown_name(s.car_ahead),
                "behind": s.gap_behind_s, "behind_name": shown_name(s.car_behind),
                "last": lap_time(s.last_lap_ms) if s.last_lap_ms > 0 else "",
                "best": lap_time(app.engineer.best) if app.engineer.best else "",
                "record": lap_time(s.record_ms) if s.record_ms else "", "rival": lap_time(s.rival_ms) if s.rival_ms else "",
                "off_first": round((app.engineer.best - s.fastest_ms) / 1000, 2) if app.engineer.best and s.fastest_ms else None,
                "delta": round(app.coach.delta, 2) if app.live and app.coach.delta is not None else None,
                "time_left": round(s.time_left_s), "lap_type": s.lap_type,
                "fuel": round(s.fuel, 1), "fuel_unit": s.fuel_unit, "plan": app.plan,
                "wear": [round(w, 1) for w in s.wear], "temp": [round(hot(t)) for t in s.tyre_temp],
                "warn": limits["warn"], "box": limits["box"], "tyre": s.tyre, "tyre_age": s.tyre_age,
                "damage": list(s.damage), "weather": s.weather, "rain": s.rain_in_min,
                "missing": s.missing, "pit_open": s.pit_open, "pit_closes": s.pit_closes,
                "flag": s.safety_car or (s.flag + " flag" if s.flag in ("yellow", "blue", "black", "chequered") else ""),
            }
        with app.radio_lock:
            radio = [m for m in app.radio if m["id"] > since]
        current = app.recorder.session
        return {**out, "live": app.live, "demo": bool(app.demo_stop), "race": race, "radio": radio,
                "listening": app.listening, "style": app.report,
                "talk": binding_name(app.cfg["push_to_talk"], app.cfg["drive_with"]),
                "review": [app.review_version, current["id"] if current and current["laps"] else None],
                "phone": app.phone.problem or (time.monotonic() - app.phone.seen < 15 if app.phone.seen else None),
                "station": app.phone.problem or app.phone.tuned > 0,
                "look": app.cfg["look"], "overlay": app.cfg["overlay"], "radar": app.cfg["radar"], "units": app.cfg["units"], "can_demo": app.f1 is not None,
                "start": {"auto": "your game", "f1": "F1"}.get(game, GAMES[game][0]),
                "how": "F1 and a few other games need a setting turned on first. You can find it under Settings, Game." if game == "auto" else GAMES[game][1]}

    def ask(self, text):
        if self._app.driver and text.strip():
            threading.Thread(target=self._app.ask, args=(text.strip()[:500],), daemon=True).start()

    def talk(self, held):
        self._app.button_held = bool(held)

    def typing(self, on):
        self._app.typing = bool(on)

    def demo(self, on, kind="race"):
        self._app.demo(bool(on), kind)

    # ---- reviews

    def reviews(self):
        return self._app.reviews()

    def review(self, session_id, choice):
        return self._app.open_review(session_id, choice)

    def records(self):
        return self._app.records.table()

    def save_picture(self, name, data):
        """Save a PNG the window drew. Returns what went wrong, or an empty text."""
        kind, _, body = str(data).partition(",")
        try:
            picture = base64.b64decode(body, validate=True)
            if kind != "data:image/png;base64" or not picture.startswith(b"\x89PNG"):
                raise ValueError("Not a picture")
            folder = pictures()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / (re.sub(r"[^\w ,-]", ".", str(name))[:80] + ".png")).write_bytes(picture)
        except (OSError, ValueError) as e:
            print(f"[picture] {e!r}")
            return "I couldn't save the picture."
        return ""

    def open_pictures(self):
        os.startfile(pictures())

    # ---- settings

    def settings(self):
        try:
            speakers, microphones = sound_devices()
        except Exception as e:
            print(f"[voice] {e!r}")
            speakers, microphones = [], []
        values, address = settings.personal(self._app.cfg), my_address()
        link = self._app.phone.link(address) if address and self._app.phone.server and self._app.cfg["phone"] else ""
        return {"values": values, "games": GAMES, "devices": DEVICES, "radio": RADIO, "languages": LANGUAGES, "topics": TOPICS, "speakers": speakers,
                "voices": {v: VOICES[v] for v in voices_for(values["language"])}, "microphones": microphones,
                "claude_ready": self._app.brain.client is not None, "version": updates.VERSION,
                "address": address, "port": self._app.cfg["f1_udp"]["port"],
                "phone": {"link": link, "code": scan_code(link)} if link else None, "station": self._app.phone.station_link(address)}

    def change(self, name, value):
        try:
            settings.change(self._app.cfg, name, value)
        except (KeyError, ValueError, TypeError) as e:
            print(f"[settings] Refused {name}: {e!r}")
            return
        if name == "claude":
            self._app.brain.connect()
        elif name == "drive_with":
            with self._app.lock:
                self._app.report = self._app._report()
        elif name in ("overlay", "radar", "radar_size"):
            self._app.show_board(name.partition("_")[0])
        elif name == "language":
            self._app.prepare_shouts()
        elif name in ("phone", "station", "console"):
            self._app.phone.follow()
        self._save()

    def new_phone_code(self):
        self._app.phone.new_key()
        self._save()

    def _save(self):
        with self._saving:                           # two changes at once would write the same file
            if self._app.driver:
                self._app.accounts.save_settings(self._app.driver, settings.personal(self._app.cfg))

    def learn_talk_button(self):
        self._app.learning = True
        try:
            binding = learn_binding(self._app.cfg["drive_with"])
            if binding:
                self.change("push_to_talk", binding)
                while binding_down(binding):         # don't start recording with the same press
                    time.sleep(0.02)
        finally:
            self._app.learning = False
        return binding_name(binding, self._app.cfg["drive_with"]) if binding else ""

    def preview(self):
        self._app.speaker.say(translate(PREVIEW, self._app.cfg["language"]), URGENT, 30)

    # ---- updates

    def find_update(self):
        try:
            self._update = updates.find()
        except Exception as e:
            print(f"[update] {e!r}")
            return {"error": "I couldn't look for updates. Check your internet connection and try again."}
        return {**(self._update or {"version": ""}), "current": updates.VERSION}

    def install_update(self):
        """Returns what went wrong. If nothing did, the app closes and the installer takes over."""
        def progress(percent):
            self._updating = percent
        try:
            progress(0)
            updates.install(self._update, progress)
        except Exception as e:
            print(f"[update] {e!r}")
            self._updating = None
            return "The update didn't work, so nothing has changed. Check your internet connection and try again."
        threading.Timer(0.5, self._window.destroy).start()      # after this answer has reached the window
        return ""


def pictures():
    """Our folder in the driver's Pictures, wherever Windows keeps those."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
        return Path(os.path.expandvars(winreg.QueryValueEx(key, "My Pictures")[0])) / "Race Engineer"


def open_windows(app, api, title="Race Engineer"):
    """The app itself, the overlay, which is the same page with only the board showing, and the radar, which draws itself."""
    import webview
    page = (HERE / "ui.html").read_text(encoding="utf-8")
    window = api._window = webview.create_window(title, html=page, js_api=api, width=1240, height=860, min_size=(900, 660))
    overlay = webview.create_window(f"{title} overlay", html=page.replace("<html ", "<html data-overlay ", 1), js_api=api,
                                    width=OVERLAY[0], height=OVERLAY[1], min_size=OVERLAY, resizable=False, hidden=True, frameless=True,
                                    on_top=True, focus=False, background_color="#174a76")
    radar = Radar(f"{title} radar", app.radar_picture, lambda x, y: app.board_at("radar", x, y))

    def ready():
        app.boards.update(overlay=overlay, radar=radar)
        app.show_boards()
    overlay.events.loaded += ready
    overlay.events.moved += lambda x, y: app.board_at("overlay", x, y)

    def close():
        overlay.destroy()
        radar.destroy()
    window.events.closed += close
    return window


def leave(app):
    """End the program at once. If Windows gets to close the voice and the microphone nicely, that often crashes."""
    app.lock.acquire(timeout=2)                      # let a lap that is being saved finish first
    sys.stdout.flush()
    sys.stderr.flush()
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)       # -1 is this program itself


def main():
    if sys.stderr is None:                           # started without a console, so keep a log instead
        DATA.mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(DATA / "engineer.log", "w", encoding="utf-8", buffering=1)
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    updates.clean()
    import webview
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    port, f1, problem = cfg["f1_udp"]["port"], None, ""
    try:
        f1 = F1Source(cfg["f1_udp"]["host"], port)
    except OSError as e:
        print(e)
        problem = f"F1 is off because another app is using port {port}. Close it and restart Race Engineer."
    accounts = Accounts()
    app = App(cfg, f1, ACSource(), accounts, sources())
    if driver := accounts.remembered():
        app.sign_in(driver)
    api = Api(app, problem)
    open_windows(app, api)
    app.start()
    webview.start()
    leave(app)


if __name__ == "__main__":
    main()
