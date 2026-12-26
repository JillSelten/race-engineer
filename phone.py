"""Your results and advice on your phone, and your engineer's voice on an Xbox or that phone, over the network at home.

Off until a driver turns it on. The phone opens the same page as the window on the PC, laid out for a small screen. It can only
look and listen, and only with the key in the scan code. Each driver has their own key, which works while they're signed in on the PC.
The radio for the Xbox is a switch of its own. It has no key, because you have to type its address with a controller.
"""
import hmac
import json
import re
import secrets
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from review import brief, title
from station import Beacon, wav_header

HERE = Path(__file__).parent
KEY = r"[0-9a-f]{16}"
HEAD = """<link rel="apple-touch-icon" href="icon.png"><link rel="icon" href="icon.png"><link rel="manifest" href="app.webmanifest">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">
<meta name="theme-color" content="#174a76">
</head>"""
MANIFEST = json.dumps({"name": "Race Engineer", "short_name": "Engineer", "start_url": "./", "display": "standalone",
                       "background_color": "#101b26", "theme_color": "#174a76",
                       "icons": [{"src": "icon.png", "sizes": "256x256", "type": "image/png"}]})


class Server(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = False         # on Windows that would let two programs share the port, and neither would work well

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)        # HTTPServer also looks up our name, which can take seconds

    def handle_error(self, request, client_address):
        """A phone that goes to sleep halfway is nothing to report."""


class Answer(BaseHTTPRequestHandler):
    timeout = 10
    disable_nagle_algorithm = True      # sound has to go out right away
    server_version, sys_version = "RaceEngineer", ""

    def do_GET(self):
        path, _, query = self.path.partition("?")
        found = re.fullmatch(rf"/({KEY})/([a-z.]*)", path)
        key, what = found.groups() if found else ("", "")
        phone = self.server.phone
        if path == "/radio" and phone.radio_on():
            self._live("audio/wav", phone.radio_on, wav_header(), 0.5)
        elif not found or not phone.app.cfg["phone"]:
            self._send(404, "text/plain", b"Scan the code in Race Engineer.")
        elif not what:                                  # the page itself is no secret, and can explain that a key is too old
            self._send(200, "text/html; charset=utf-8", phone.page())
        elif what == "icon.png":
            ico = (HERE / "app.ico").read_bytes()
            self._send(200, "image/png", ico[ico.rindex(b"\x89PNG"):])          # the largest one comes last
        elif what == "app.webmanifest":
            self._send(200, "application/manifest+json", MANIFEST.encode())
        elif what == "listen" and phone.look(key, "state", {})[0]:
            self._live("application/octet-stream", lambda: phone.known(key))
        else:
            ask = {name: values[0] for name, values in parse_qs(query).items()}
            known, data = phone.look(key, what, ask)
            self._send(200 if known else 404, "application/json", json.dumps(data).encode())

    def _live(self, kind, on, start=b"", ahead=0.0):
        """The engineer's voice, until one of us stops."""
        phone, radio = self.server.phone, bool(start)
        self._head(200, kind)
        phone.tuned += radio
        try:
            self.wfile.write(start)
            if radio:
                phone.app.tuned_in()
            phone.app.speaker.station.play(self.wfile.write, on, ahead)
        finally:
            phone.tuned -= radio

    def _send(self, status, kind, body):
        self._head(status, kind, ("Content-Length", len(body)))
        self.wfile.write(body)

    def _head(self, status, kind, *more):
        self.send_response(status)
        for name, value in (*more, ("Content-Type", kind), ("Cache-Control", "no-store"),
                            ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                            ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; img-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'")):
            self.send_header(name, str(value))
        self.end_headers()

    def log_message(self, *_):
        pass


class Phone:
    def __init__(self, app):
        self.app, self.server, self.beacon, self.problem = app, None, None, ""
        self.seen = None                                # when a phone with the right key last asked for something
        self.tuned = 0                                  # how many players have the radio on
        self.lock = threading.Lock()

    def follow(self):
        """Start or stop, the way the driver who is signed in wants it."""
        with self.lock:
            cfg, wanted = self.app.cfg, bool(self.app.driver and self.app.cfg["phone"]) or self.radio_on()
            self.seen, self.problem = None, ""
            if wanted and cfg["phone"] and not cfg["phone_key"]:
                self.new_key()
            if wanted and not self.server:
                at = cfg["phone_server"]
                try:
                    self.server = Server((at["host"], at["port"]), Answer)
                except OSError as e:
                    print(f"[phone] {e!r}")
                    self.problem = f"Another program is using port {at['port']}, so your phone or Xbox can't reach me. Close it, then turn this off and on."
                    return
                self.server.phone = self
                threading.Thread(target=self.server.serve_forever, daemon=True).start()
            elif not wanted and self.server:
                self.server.shutdown()
                self.server.server_close()
                self.server = None
            if self.beacon and not self.radio_on():
                self.beacon.close()
                self.beacon = None
            elif self.server and self.radio_on() and not self.beacon:
                try:
                    self.beacon = Beacon(*self.server.server_address[:2])
                except OSError as e:
                    print(f"[radio] {e!r}")             # then you type the address

    def new_key(self):
        """Phones that have the old one can't look any more."""
        self.app.cfg["phone_key"], self.seen = secrets.token_hex(8), None

    def link(self, address):
        cfg = self.app.cfg
        return f"http://{address}:{cfg['phone_server']['port']}/{cfg['phone_key']}/"

    def radio_on(self):
        return bool(self.app.driver and self.app.cfg["console"] and self.app.cfg["station"])

    def station_link(self, address):
        return f"http://{address}:{self.app.cfg['phone_server']['port']}/radio" if address and self.server and self.radio_on() else ""

    @staticmethod
    def page():
        return (HERE / "ui.html").read_text(encoding="utf-8").replace("<html ", "<html data-phone ", 1).replace("</head>", HEAD, 1).encode()

    def look(self, key, what, ask):
        """(is this the key of who is driving now, the answer)"""
        driver = self.app.driver
        known = lambda: self.app.driver == driver and self.known(key)
        if not known() or what not in self.CAN_SEE:
            return False, None
        self.seen = time.monotonic()
        data = self.CAN_SEE[what](self, ask)
        return (True, data) if known() else (False, None)       # someone else may have signed in meanwhile

    def known(self, key):
        return bool(self.app.driver and self.app.cfg["phone"] and hmac.compare_digest(key, self.app.cfg["phone_key"]))

    def _state(self, _):
        newest = next(iter(self.app.reviews()), [None])[0]
        return {"driver": self.app.name, "units": self.app.cfg["units"], "style": self.app.report, "review": [self.app.review_version, newest]}

    def _advice(self, _):
        """What the engineer says about the latest session."""
        for session_id, _ in self.app.reviews():
            if session := self.app.session(session_id):
                return {"title": title(session), "text": brief(session, self.app.cfg["units"] == "imperial")}
        return None

    CAN_SEE = {"state": _state, "advice": _advice, "reviews": lambda self, _: self.app.reviews(), "records": lambda self, _: self.app.records.table(),
               "review": lambda self, ask: self.app.open_review(ask.get("session", ""), ask.get("lap", "race"))}


def scan_code(link):
    """The link as a QR code: (how many squares wide, an SVG path), with the empty border it needs."""
    import segno
    rows = list(segno.make(link, error="m", micro=False).matrix_iter(border=4))
    return len(rows), "".join(f"M{x} {y}h1v1h-1z" for y, row in enumerate(rows) for x, dark in enumerate(row) if dark)
