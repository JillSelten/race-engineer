"""Driver accounts on this PC. Each driver has their own settings, driving data and race reviews.

Passwords are stored as salted scrypt hashes. The login keeps drivers apart in the app; it doesn't
encrypt the files, so anyone with access to this Windows account can still open them.
"""
import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path

DATA = Path.home() / ".race-engineer"
MIN_PASSWORD = 4


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


class Accounts:
    def __init__(self, root=DATA):
        self.root = Path(root)

    def folder(self, driver):
        if not re.fullmatch(r"[0-9a-f]{16}", driver or ""):
            raise ValueError("No such driver.")
        return self.root / "drivers" / driver

    def _read(self, driver):
        return json.loads((self.folder(driver) / "profile.json").read_text(encoding="utf-8"))

    def _write(self, driver, profile):
        path = self.folder(driver) / "profile.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_text(json.dumps(profile, indent=2), encoding="utf-8")
        part.replace(path)

    def list(self):
        found = []
        for path in (self.root / "drivers").glob("*/profile.json"):
            try:
                found.append({"id": path.parent.name, "name": self._read(path.parent.name)["name"]})
            except (ValueError, KeyError, OSError) as e:
                print(f"[accounts] Skipping {path}: {e!r}")
        return sorted(found, key=lambda d: d["name"].lower())

    def create(self, name, password, settings):
        name = " ".join(name.split())[:40]
        if not name:
            raise ValueError("Type a driver name.")
        if any(d["name"].lower() == name.lower() for d in self.list()):
            raise ValueError(f"There's already a driver called {name}. Pick another name.")
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"Use a password of at least {MIN_PASSWORD} characters.")
        driver, salt = secrets.token_hex(8), secrets.token_hex(16)
        self._write(driver, {"name": name, "salt": salt, "password": _hash(password, salt), "settings": settings})
        return driver

    def check(self, driver, password):
        profile = self._read(driver)
        return hmac.compare_digest(profile["password"], _hash(password, profile["salt"]))

    def profile(self, driver):
        """(name, settings)"""
        profile = self._read(driver)
        return profile["name"], profile["settings"]

    def save_settings(self, driver, settings):
        self._write(driver, {**self._read(driver), "settings": settings})

    # ---- "keep me signed in"

    def remember(self, driver):
        path = self.root / "signed_in"
        if driver:
            path.write_text(driver, encoding="utf-8")
        else:
            path.unlink(missing_ok=True)

    def remembered(self):
        try:
            driver = (self.root / "signed_in").read_text(encoding="utf-8").strip()
            self._read(driver)
            return driver
        except (OSError, ValueError):
            return None
