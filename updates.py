"""Updates: looks for a newer release on GitHub. Nothing is downloaded or installed until the driver presses Update."""
import ctypes
import hashlib
import json
import os
import subprocess
import urllib.request

from accounts import DATA

VERSION = "1.6.1"             # raise this for every release, see README
LATEST = "https://api.github.com/repos/JillSelten/race-engineer/releases/latest"
SETUP = "RaceEngineerSetup.exe"


def newer(a, b):
    """Is version a newer than b? ("1.10" is newer than "1.9", "1.0.0" is the same as "1.0")"""
    parts = lambda v: [int(n) for n in v.split(".")] + [0] * (4 - len(v.split(".")))
    return parts(a) > parts(b)


def fetch(url, target, progress, sha256=None):
    """Download to a file. The file only appears once it's complete and, if a hash is given, the right one."""
    part, check, got = target.with_suffix(".part"), hashlib.sha256(), 0
    with urllib.request.urlopen(url, timeout=30) as src, open(part, "wb") as out:
        total = int(src.headers["Content-Length"])
        while chunk := src.read(1 << 20):
            out.write(chunk)
            check.update(chunk)
            got += len(chunk)
            progress(100 * got // total)
    if got != total or (sha256 and check.hexdigest() != sha256):
        part.unlink()
        raise OSError("The download was cut off or damaged. Restart the app to try again.")
    part.replace(target)


def find():
    """The newest release as {version, url, sha256, news}, or None if this is the newest already."""
    request = urllib.request.Request(LATEST, headers={"Accept": "application/vnd.github+json", "User-Agent": "RaceEngineer"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        release = json.load(reply)
    version = release["tag_name"].removeprefix("v")
    if not newer(version, VERSION):
        return None
    setup = {a["name"]: a for a in release["assets"]}[SETUP]
    kind, _, sha256 = setup["digest"].partition(":")
    if kind != "sha256" or not sha256:
        raise ValueError("The release has no SHA-256 to check the download with")
    return {"version": version, "url": setup["browser_download_url"], "sha256": sha256, "news": release["body"] or ""}


def install(update, progress):
    """Download the installer and start it. It closes this app, replaces it and opens the new one."""
    DATA.mkdir(exist_ok=True)
    fetch(update["url"], DATA / SETUP, progress, update["sha256"])
    ctypes.windll.kernel32.SetDllDirectoryW(None)       # the installer shouldn't look for DLLs in our folder
    subprocess.Popen([str(DATA / SETUP), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def clean():
    """Remove the installer of the last update. If it's still finishing, the next start does it."""
    try:
        (DATA / SETUP).unlink(missing_ok=True)
    except OSError:
        pass
