"""Keeps the download engine (yt-dlp) current in the installed app.

Facebook and Instagram change their pages often, so the engine must update more often than the app.
A new version is fetched from PyPI once a day, checked against PyPI's SHA-256, unpacked
in the data folder, and used from the next start. If it can't load, the bundled one is used.
"""
import hashlib
import importlib
import io
import re
import shutil
import sys
import time
import zipfile

PYPI = "https://pypi.org/pypi/yt-dlp/json"


def number(version):
    return tuple(int(n) for n in re.findall(r"\d+", version)[:4])


def use_latest(data):
    marker = data / "engine" / "current.txt"
    try:
        folder = data / "engine" / marker.read_text().strip()
        if not (folder / "yt_dlp" / "version.py").is_file():
            return
    except OSError:
        return
    # A newer app version may bring a newer engine than the one downloaded earlier.
    import importlib.util
    bundled = importlib.util.find_spec("yt_dlp")
    if bundled:
        import pathlib
        m = re.search(r"__version__ = '([^']+)'",
                      (pathlib.Path(bundled.origin).parent / "version.py").read_text(encoding="utf-8"))
        if m and number(m.group(1)) >= number(folder.name):
            return
    sys.path.insert(0, str(folder))
    importlib.invalidate_caches()
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            ydl.get_info_extractor("Facebook")
            ydl.get_info_extractor("Instagram")
    except Exception:  # noqa: BLE001
        sys.path.remove(str(folder))
        for name in [n for n in sys.modules if n.split(".")[0] == "yt_dlp"]:
            del sys.modules[name]
        importlib.invalidate_caches()
        marker.unlink(missing_ok=True)


def update(data, running, log):
    import requests
    home = data / "engine"
    home.mkdir(exist_ok=True)
    checked = home / "checked.txt"
    try:
        if checked.exists() and time.time() - checked.stat().st_mtime < 86400:
            return
        info = requests.get(PYPI, timeout=20).json()
        latest = info["info"]["version"]
        if number(latest) > number(running):
            wheel = next(f for f in info["urls"] if f["filename"].endswith("-py3-none-any.whl"))
            body = requests.get(wheel["url"], timeout=120).content
            if hashlib.sha256(body).hexdigest() != wheel["digests"]["sha256"]:
                raise ValueError("the download does not match its checksum")
            fresh, target = home / "new", home / re.sub(r"[^\w.]", "", latest)
            shutil.rmtree(fresh, ignore_errors=True)
            shutil.rmtree(target, ignore_errors=True)
            zipfile.ZipFile(io.BytesIO(body)).extractall(fresh)
            fresh.rename(target)
            (home / "current.txt").write_text(target.name)
            for old in home.iterdir():
                if old.is_dir() and old.name not in (target.name, running):
                    shutil.rmtree(old, ignore_errors=True)
            log.info("engine %s downloaded, used from the next start", latest)
        checked.touch()
    except Exception as e:  # noqa: BLE001 - an update must never stop the app
        log.info("engine update skipped: %s", e)
