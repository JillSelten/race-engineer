"""Your best lap at every track, kept for good. Reviews only go back 50 sessions, this doesn't forget."""
import json

KEEP_SESSIONS = 40      # points in the progress chart of one track


class Records:
    def __init__(self, path=None):
        self.path, self.tracks = path, {}
        if path and path.exists():
            try:
                self.tracks = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                print(f"[records] Couldn't read {path.name}, starting fresh: {e!r}")

    @staticmethod
    def _key(game, track, car):
        return f"{game}|{track}|{car}"

    def best(self, game, track, car=""):
        """Your best lap there in ms, or 0."""
        return self.tracks.get(self._key(game, track, car), {}).get("ms", 0)

    def add(self, session, lap, car=""):
        """Count a lap from the Recorder, and remember it if it's your best."""
        here = self.tracks.setdefault(self._key(session["game"], session["track"], car), {
            "game": session["game"], "track": session["track"], "car": car, "ms": 0, "laps": 0, "metres": 0, "sessions": []})
        here["laps"] += 1
        here["metres"] += round(session["length"])
        if not lap["note"]:
            if not here["ms"] or lap["ms"] < here["ms"]:
                here.update(ms=lap["ms"], when=session["started"], kind=session["kind"], tyre=lap["tyre"])
            sessions = here["sessions"]
            if sessions and sessions[-1][0] == session["started"]:
                sessions[-1][1] = min(sessions[-1][1], lap["ms"])
            else:
                sessions.append([session["started"], lap["ms"]])
                del sessions[:-KEEP_SESSIONS]
        self._save()

    def table(self):
        """Everything, with the track you drove last on top."""
        return sorted((t for t in self.tracks.values() if t["ms"]), key=lambda t: t["sessions"][-1][0], reverse=True)

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps(self.tracks), encoding="utf-8")
            part.replace(self.path)
