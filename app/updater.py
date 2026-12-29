"""Tells the person about a new version on GitHub and installs it when they say so.

update.json is written when the setup file is built: {"repo_id": "123", "version": "1.1.7"}.
Without a repo_id, updating is off. The number is used and not the name, because a name can be
taken over by someone else after a repository is renamed or deleted. The number cannot.
"""
import hashlib
import json
import re
import subprocess
import threading
import time
from pathlib import Path

import requests

SETUP = "FacebookVideoDownloader-setup.exe"
CHECK_EVERY = 3 * 3600
API = "https://api.github.com"
DOWNLOADS = r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/"


def number(version):
    return tuple(int(n) for n in re.findall(r"\d+", version or "")[:4])


class Updater:
    def __init__(self, data, log, busy, tell):
        self.data, self.log, self.busy, self.tell = data, log, busy, tell
        try:
            info = json.loads(Path(__file__).with_name("update.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        self.repo = str(info.get("repo_id") or "")
        self.version = info.get("version") or ""
        self.asset = None
        self.lock = threading.Lock()
        self.status = {"state": "none", "version": self.version, "latest": "", "notes": "", "percent": 0, "error": None}

    def start(self):
        (self.data / "update" / SETUP).unlink(missing_ok=True)  # already installed, or never finished
        if self.repo:
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            self.check()
            time.sleep(CHECK_EVERY)

    def check(self):
        if not self.repo or self.status["state"] in ("downloading", "installing"):
            return
        try:
            r = requests.get(f"{API}/repositories/{self.repo}/releases/latest", timeout=20,
                             headers={"Accept": "application/vnd.github+json"})
            if r.status_code == 404:  # nothing published yet
                return
            r.raise_for_status()
            release = r.json()
            latest = release["tag_name"].lstrip("v")
            asset = next((a for a in release["assets"] if a["name"] == SETUP), None)
            if release.get("draft") or release.get("prerelease"):
                return
            if not asset or number(latest) <= number(self.version):
                return
            if latest != self.status["latest"]:  # once for each version
                self.tell(f"Version {latest} is ready", "Open the app to update.")
            self.asset = asset
            self.status.update(state="available", latest=latest, notes=(release.get("body") or "").strip()[:600],
                               error=None)
            self.log.info("version %s is available (this is %s)", latest, self.version)
        except Exception as e:  # noqa: BLE001 - offline is normal
            self.log.info("update check skipped: %s", str(e)[:200])

    def install(self):
        with self.lock:
            if self.status["state"] not in ("available", "failed") or not self.asset:
                return "none"
            if self.busy():
                return "busy"
            self.status.update(state="downloading", percent=0, error=None)
        threading.Thread(target=self._install, daemon=True).start()
        return None

    def _install(self):
        folder = self.data / "update"
        target = folder / SETUP
        try:
            folder.mkdir(exist_ok=True)
            digest = self.asset.get("digest") or ""
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise ValueError("GitHub gave no checksum for the setup file")
            if not re.match(DOWNLOADS, self.asset["browser_download_url"]):
                raise ValueError("the setup file is not on GitHub")
            sha, done, total = hashlib.sha256(), 0, self.asset["size"]
            with requests.get(self.asset["browser_download_url"], stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(target, "wb") as f:
                    for block in r.iter_content(1 << 18):
                        f.write(block)
                        sha.update(block)
                        done += len(block)
                        self.status["percent"] = min(99, int(100 * done / total)) if total else 0
            if "sha256:" + sha.hexdigest() != digest:
                raise ValueError("the setup file does not match its checksum")
            self.status.update(state="installing", percent=100)
            self.log.info("installing version %s", self.status["latest"])
            # The setup closes this app, so it must not end together with it.
            subprocess.Popen([str(target), "/S", "/RELAUNCH"], cwd=str(self.data), close_fds=True,
                             creationflags=0x01000000 | 0x00000008)  # BREAKAWAY_FROM_JOB | DETACHED_PROCESS
            time.sleep(120)
            raise RuntimeError("the setup did not start")
        except Exception as e:  # noqa: BLE001
            self.log.warning("update failed: %s", str(e)[:300])
            target.unlink(missing_ok=True)
            self.status.update(state="failed", error="failed")
