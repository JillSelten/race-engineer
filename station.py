"""What your engineer says, as a live radio station on your network.

An Xbox doesn't let an app like this run next to a game, but it does play music under one. So a music app there plays this. In
between two messages it sends silence, because a player gives up on a station that stops sending.
"""
import socket
import struct
import threading
import time

import numpy as np

RATE = 24000
FIRST = 0.15                    # seconds of silence before a message, so a hiccup in the network doesn't chop it up


def wav_header():
    """For a recording that never ends."""
    endless = 0xFFFFFFFF
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", endless, b"WAVE", b"fmt ", 16, 1, 1, RATE, RATE * 2, 2, 16, b"data", endless)


class Muted:
    """Takes sound at the speed of a real speaker, for when you only listen somewhere else."""

    def __enter__(self):
        self.end = time.monotonic()
        return self

    def __exit__(self, *_):
        time.sleep(max(0, self.end - time.monotonic()))

    def write(self, audio):
        self.end = max(self.end, time.monotonic()) + len(audio) / RATE
        time.sleep(max(0, self.end - time.monotonic() - 0.1))


class Beacon:
    """Answers an Xbox that asks the whole network where the radio is, so you don't have to type an address with a controller."""
    ASK, HERE = b"race-engineer?", b"race-engineer %d"

    def __init__(self, host, port):
        self.port, self.sock = port, socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind((host, port))
        except OSError:
            self.sock.close()
            raise
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.sock.fileno() != -1:
            try:
                data, who = self.sock.recvfrom(2048)
                if data == self.ASK:
                    self.sock.sendto(self.HERE % self.port, who)
            except OSError:                                     # someone else's junk, or we're closed
                time.sleep(0.05)

    def close(self):
        self.sock.close()


class Station:
    def __init__(self):
        self.listeners, self.lock = [], threading.Lock()

    def put(self, audio):
        """Sound between -1 and 1. Everyone who listens gets it."""
        with self.lock:
            for waiting in self.listeners:
                if not waiting:
                    waiting += bytes(2 * int(FIRST * RATE))
                waiting += (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    def play(self, send, on, ahead=0.0):
        """Send to one player for as long as on() says so. ahead: seconds of silence it gets at once, to fill its own buffer."""
        waiting = bytearray()
        with self.lock:
            self.listeners.append(waiting)
        try:
            send(bytes(2 * int(ahead * RATE)))
            last = time.monotonic()
            while on():
                time.sleep(0.04)
                many = int((time.monotonic() - last) * RATE)
                last += many / RATE
                many = min(many, RATE)                          # the PC was asleep, so don't send all of that
                with self.lock:
                    piece = bytes(waiting[:2 * many])
                    del waiting[:2 * many]
                send(piece.ljust(2 * many, b"\0"))
        except OSError:
            pass                                                # it stopped listening
        finally:
            with self.lock:
                self.listeners = [w for w in self.listeners if w is not waiting]
