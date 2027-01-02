"""Facebook and Instagram Downloader (Flask + yt-dlp)."""
import copy
import html
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote_plus, urljoin, urlparse

import requests

# The installed Windows app sets DATA_DIR. Browser mode (start.bat) leaves it empty.
DATA = Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else None
DESKTOP = DATA is not None
if DESKTOP:
    DATA.mkdir(parents=True, exist_ok=True)
    import desk
    import engine
    import updater
    engine.use_latest(DATA)
import yt_dlp
from curl_cffi import requests as browser_requests
from flask import Flask, abort, jsonify, render_template, request, send_file

APP_NAME = os.environ.get("APP_NAME", "Facebook and Instagram Downloader")
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
MAX_FILE_MB = int(os.environ.get("MAX_FILE_MB", "2000"))
SEARCHES_PER_MINUTE = int(os.environ.get("SEARCHES_PER_MINUTE", "20"))
KEEP_SECONDS = 30 * 60  # finished files and search results are dropped after this

FFMPEG = os.environ.get("FFMPEG")
if not FFMPEG:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
if DESKTOP:
    WORK = DATA / "working"
    shutil.rmtree(WORK, ignore_errors=True)  # left over if the PC was switched off mid-download
    WORK.mkdir(exist_ok=True)
else:
    WORK = Path(tempfile.mkdtemp(prefix="fbvd-"))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36")

app = Flask(__name__)
log = logging.getLogger("downloader")
log.setLevel(logging.INFO)
LOG_FILE = (DATA or Path(__file__).parent) / "log.txt"
_handlers = [logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=300_000, backupCount=1,
                                                  encoding="utf-8", delay=True)]
if sys.stderr:  # the windowed app has no console
    _handlers.append(logging.StreamHandler())
for _h in _handlers:
    _h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    log.addHandler(_h)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
if os.environ.get("BEHIND_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

pool = ThreadPoolExecutor(max_workers=3)
lookers = ThreadPoolExecutor(max_workers=6)
lock = threading.Lock()
found = {}  # token -> {"at", "info", "options"}
jobs = {}   # id -> {"at", "state", "percent", "path", "name", "error"}
hits = defaultdict(deque)


def working():
    return sum(j["state"] in ("waiting", "downloading", "finishing") for j in jobs.values())


mine = desk.Desk(DATA) if DESKTOP else None
updates = updater.Updater(DATA, log, working, mine.tell) if DESKTOP else None


class Problem(Exception):
    """An error with a code that the page turns into a readable message."""


# ---------- links ----------

def is_on(url, names):
    """Only these sites and their subdomains, never a look-alike address."""
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return False
    return (p.scheme in ("http", "https") and port in (None, 80, 443) and not p.username
            and (host in names or host.endswith(tuple("." + n for n in names if n != "fb.watch"))))


def is_facebook(url):
    return is_on(url, ("facebook.com", "fb.watch", "fb.com"))


def is_instagram(url):
    return is_on(url, ("instagram.com",))


def instagram_post(url):
    """The plain link of one post, without tracking: /reel/, /reels/, /p/ and /tv/, also after a user name."""
    if not is_instagram(url):
        return None
    m = re.match(r"/(?:(?!share/)[^/]+/)?(reels?|p|tv)/(?!audio(?:/|$))([\w-]{5,})(?:/|$)", urlparse(url).path)
    return f"https://www.instagram.com/{'p' if m[1] == 'p' else 'reel'}/{m[2]}/" if m else None


def clean_link(text):
    m = re.search(r"https?://\S+|(?:[\w-]+\.)*(?:facebook\.com|fb\.watch|fb\.com|instagram\.com)/\S+", text or "", re.I)
    if not m:
        raise Problem("bad_link")
    url = m.group(0)
    if not url.lower().startswith("http"):
        url = "https://" + url
    if not is_facebook(url) and not is_instagram(url):
        raise Problem("bad_link")
    return url


def after_login(url):
    """facebook.com/login/?next=<real link> -> the real link. Instagram does the same under /accounts/login."""
    p = urlparse(url)
    if p.path.startswith(("/login", "/accounts/login")):
        nxt = parse_qs(p.query).get("next", [""])[0]
        nxt = nxt and urljoin(url, nxt)
        if nxt and (instagram_post(nxt) if is_instagram(url) else is_facebook(nxt)):
            return nxt
        raise Problem("private")
    return url


PAGE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9", "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Sec-Fetch-User": "?1",
}


def get_like_chrome(url):
    r = browser_requests.get(url, impersonate="chrome", allow_redirects=False, timeout=25,
                             headers={"Accept-Language": "en-US,en;q=0.9"})
    return r.status_code, r.headers.get("location"), r.text


def get_plain(url):
    r = requests.get(url, headers=PAGE_HEADERS, allow_redirects=False, timeout=25)
    r.encoding = "utf-8"
    return r.status_code, r.headers.get("location"), r.text


def open_page(url, get):
    """Fetch a page, following redirects by hand so we never leave Facebook or Instagram."""
    same_site = is_instagram if is_instagram(url) else is_facebook
    for _ in range(8):
        status, location, text = get(url)
        if status in (301, 302, 303, 307, 308) and location:
            url = after_login(urljoin(url, location))
            if not same_site(url):
                raise Problem("share_failed")
            if instagram_post(url) or (is_facebook(url) and video_id_in(url)):
                return url, ""
            continue
        return url, text
    raise Problem("share_failed")


def video_id_in(url):
    p = urlparse(url)
    m = re.search(r"/(?:reel|reels|videos)/(?:[^/]+/)*?(\d{6,})(?:/|$)", p.path)
    if m:
        return m.group(1)
    if p.path.rstrip("/") in ("/watch", "/watch/live", "/video.php", "/video/video.php", "/video/embed"):
        q = parse_qs(p.query)
        v = (q.get("v") or q.get("video_id") or [""])[0]
        return v if v.isdigit() else None
    return None


def meta(page, name):
    m = re.search(rf'<meta property="{re.escape(name)}" content="([^"]*)"', page)
    return html.unescape(m.group(1)) if m else ""


def is_short(url):
    p = urlparse(url)
    return p.hostname.lower() in ("fb.watch", "fb.com", "www.fb.com") or p.path.startswith("/share/")


def resolve(url):
    """Turn a share link (fb.watch, /share/r/...) into the real video link."""
    if is_instagram(url):
        return resolve_instagram(url)
    if not is_short(url):
        return url
    last = None
    for get in (get_like_chrome, get_plain):
        try:
            final, page = open_page(url, get)
        except Exception as e:  # noqa: BLE001 - try the next way
            log.info("share link: %s gave %s", get.__name__, e or type(e).__name__)
            last = e
            continue
        canonical = re.search(r'<link rel="canonical" href="([^"]+)"', page)
        for candidate in (final, meta(page, "og:url"), html.unescape(canonical.group(1)) if canonical else ""):
            if candidate and is_facebook(candidate) and not is_short(candidate) and (
                    video_id_in(candidate) or re.search(r"/posts/|/permalink|story_fbid=", candidate)):
                return candidate
        ids = set(re.findall(r'"video_id":"(\d+)"', page))
        if len(ids) == 1:
            return f"https://www.facebook.com/reel/{ids.pop()}"
        log.info("share link: %s ended at %s (%d characters), no video link in it",
                 get.__name__, urlparse(final).path, len(page))
    if isinstance(last, Problem):
        raise last
    raise Problem(explain(last) if last and explain(last) == "network" else "share_failed")


def resolve_instagram(url):
    post = instagram_post(url)
    if post:
        return post
    if not urlparse(url).path.startswith("/share/"):
        raise Problem("one_video")  # a profile, a Story, a sound...
    last = None
    for get in (get_like_chrome, get_plain):
        try:
            final, page = open_page(url, get)
        except Exception as e:  # noqa: BLE001 - try the next way
            log.info("share link: %s gave %s", get.__name__, e or type(e).__name__)
            last = e
            continue
        canonical = re.search(r'<link rel="canonical" href="([^"]+)"', page)
        for candidate in (final, meta(page, "og:url"), html.unescape(canonical.group(1)) if canonical else ""):
            if candidate and instagram_post(candidate):
                return instagram_post(candidate)
    if isinstance(last, Problem):
        raise last
    raise Problem("network" if last and explain(last) == "network" else "share_failed")


# ---------- reading a video ----------

def ydl_options(**extra):
    return {
        "quiet": True, "no_warnings": True, "noprogress": True,
        "allowed_extractors": ["facebook", "facebook:reel", "instagram"],
        "socket_timeout": 25, "retries": 3, "cachedir": False,
        "ffmpeg_location": FFMPEG,
        **extra,
    }


def extract(url):
    """Read the normal page first; if that fails, ask Facebook's own embed player."""
    with yt_dlp.YoutubeDL(ydl_options(skip_download=True)) as ydl:
        try:
            return ydl.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            video_id = video_id_in(url) if is_facebook(url) else None
            if not video_id:
                raise
            log.info("normal page failed (%s), trying the embed player", str(e)[:200])
            try:
                return ydl.process_ie_result(from_embed(ydl, video_id), download=False)
            except Exception as e2:  # noqa: BLE001
                log.info("embed player failed: %s", str(e2)[:200] or type(e2).__name__)
                raise e from None


def parse_embed(page, video_id):
    for m in re.finditer(r'"videoData":\s*(?=\[)', page):
        try:
            items, _ = json.JSONDecoder().raw_decode(page, m.end())
        except ValueError:
            continue
        for item in items:
            if isinstance(item, dict) and str(item.get("video_id")) == video_id and (
                    item.get("hd_src") or item.get("sd_src")):
                return item
    raise Problem("private")  # Facebook leaves the player empty for videos the public can't see


def from_embed(ydl, video_id):
    link = f"https://www.facebook.com/reel/{video_id}"
    data = error = None
    for get in (get_like_chrome, get_plain):
        for page_url in (f"https://www.facebook.com/plugins/video.php?href={quote(link, safe='')}",
                         f"https://www.facebook.com/video/embed?video_id={video_id}"):
            try:
                data = parse_embed(open_embed(page_url, get), video_id)
                break
            except Exception as e:  # noqa: BLE001
                error = e
        if data:
            break
    if not data:
        raise error

    formats = [{"format_id": name, "url": data[key], "ext": "mp4", "quality": q}
               for name, key, q in (("sd", "sd_src", -3), ("hd", "hd_src", -2)) if data.get(key)]
    manifest = data.get("dash_manifest")
    if manifest:
        try:
            if "%3C" in manifest[:200]:
                manifest = unquote_plus(manifest)
            formats += ydl.get_info_extractor("Facebook")._parse_mpd_formats(ET.fromstring(manifest))
        except Exception as e:  # noqa: BLE001 - HD and SD still work without it
            log.info("size list unreadable: %s", e)

    title = thumbnail = ""
    for get in (get_like_chrome, get_plain):  # the embed player has no caption
        try:
            page = open_embed(link, get)
            title, thumbnail = meta(page, "og:title"), meta(page, "og:image")
        except Exception:  # noqa: BLE001
            continue
        if title:
            break
    parts = [p.strip() for p in title.split(" | ")]
    seconds = re.search(r'mediaPresentationDuration="PT(?:(\d+)H)?(?:(\d+)M)?([\d.]+)S"', manifest or "")
    duration = (int(seconds[1] or 0) * 3600 + int(seconds[2] or 0) * 60 + float(seconds[3])) if seconds else None
    return {"id": video_id, "title": title or f"Facebook video {video_id}", "formats": formats,
            "uploader": parts[-1] if len(parts) > 1 else None, "thumbnail": thumbnail or None, "duration": duration,
            "extractor": "facebook", "extractor_key": "Facebook", "webpage_url": link}


def open_embed(url, get):
    for _ in range(5):
        status, location, text = get(url)
        if status in (301, 302, 303, 307, 308) and location:
            url = after_login(urljoin(url, location))
            if not is_facebook(url):
                raise Problem("not_found")
            continue
        return text
    raise Problem("not_found")


def explain(error):
    if isinstance(error, Problem):
        return str(error)
    msg = str(error).lower()
    if "no video found" in msg:  # this message also mentions logging in
        return "not_found"
    if any(w in msg for w in ("rate-limit", "http error 429", "too many requests")):
        return "limited"
    if any(w in msg for w in ("log in", "login", "registered users", "private", "cookies", "age-restricted")):
        return "private"
    if any(w in msg for w in ("max-filesize", "too large")):
        return "too_big"
    if any(w in msg for w in ("unsupported url", "no suitable extractor")):
        return "bad_link"
    if any(w in msg for w in ("timed out", "getaddrinfo", "resolve", "connection", "network", "proxy", "could not connect")):
        return "network"
    if any(w in msg for w in ("no video", "not available", "not found", "404", "isn't available", "removed", "no longer")):
        return "not_found"
    return "changed"


def size_of(f):
    return f.get("filesize") or f.get("filesize_approx") or 0


def weigh(url):
    """The size of a file on the site's own file server, which may point to another one of its servers."""
    r = requests.head(url, headers={"User-Agent": UA}, timeout=8, allow_redirects=True)
    size = r.headers.get("content-length") or ""
    return int(size) or None if r.ok and size.isdigit() else None


def measure(info):
    """Facebook doesn't say how big its HD and SD files are, so ask its file server."""
    for f in info.get("formats") or []:
        host = urlparse(f.get("url") or "").hostname or ""
        if f.get("format_id") in ("hd", "sd") and not size_of(f) and host.endswith(".fbcdn.net"):
            try:
                f["filesize"] = weigh(f["url"])
            except requests.RequestException:
                return


def read_file(url):
    """Ask FFmpeg what is in a video file. It reads only the start of it."""
    out = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-protocol_whitelist", "https,tls,tcp,crypto",
                          "-rw_timeout", "15000000", "-user_agent", UA, "-i", url],
                         capture_output=True, stdin=subprocess.DEVNULL, timeout=25, creationflags=NO_WINDOW,
                         check=False).stderr.decode("utf-8", "replace")
    film = re.search(r"Video: (\w+).*?, (\d{2,5})x(\d{2,5})", out)
    long = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    return {"codec": film and film[1], "width": film and int(film[2]), "height": film and int(film[3]),
            "sound": "Audio: " in out, "seconds": int(long[1]) * 3600 + int(long[2]) * 60 + float(long[3]) if long else 0}


def complete_instagram(info, post):
    """Without a login Instagram gives no size, length or sound details, so read them from the file itself."""
    whole, seen, formats = {}, set(), []
    for f in info.get("formats") or []:
        p = urlparse(f.get("url") or "")
        if f.get("height") or f.get("vcodec") == "none":
            formats.append(f)
        elif p.path not in seen and p.scheme == "https" and (p.hostname or "").endswith((".fbcdn.net", ".cdninstagram.com")):
            seen.add(p.path)  # the same file is listed up to three times
            try:
                whole = read_file(f["url"])
                f["filesize"] = weigh(f["url"])
            except (requests.RequestException, subprocess.SubprocessError, OSError) as e:
                log.info("file details unreadable: %s", type(e).__name__)
            if whole.get("codec"):
                f.update(vcodec=whole["codec"], width=whole["width"], height=whole["height"],
                         acodec="aac" if whole["sound"] else "none")
            formats.append(f)
    if whole.get("sound") and not any(f.get("vcodec") == "none" for f in formats):
        # the sharper sizes came without their sound: only the whole file is any good
        formats = [f for f in formats if f.get("acodec") != "none"]
    info["formats"] = formats
    info["duration"] = info.get("duration") or whole.get("seconds") or None
    for f in formats:
        if not size_of(f) and f.get("tbr") and info["duration"]:
            f["filesize_approx"] = int(f["tbr"] * 125 * info["duration"])
    for k in ("uploader", "channel", "thumbnail"):
        info[k] = info.get(k) or post.get(k)
    who = info["uploader"] or info["channel"] or ""
    text = next((t.strip() for t in (info.get("description") or post.get("description") or "").splitlines() if t.strip()), "")
    if len(text) > 120:
        text = text[:117].rstrip() + "..."
    info["title"] = " | ".join(t for t in (text or "Instagram video", who) if t)


def options_for(info):
    """Turn yt-dlp's formats into one row per quality, plus MP3."""
    fmts = [f for f in info.get("formats") or [] if f.get("url")]
    audio = [f for f in fmts if f.get("vcodec") == "none" and f.get("acodec") != "none"]
    best_audio = max(audio, key=lambda f: ((f.get("ext") == "m4a"), f.get("abr") or f.get("tbr") or 0), default=None)
    video = [f for f in fmts if f.get("vcodec") != "none"]

    def is_h264(f):
        return (f.get("vcodec") or "avc1").startswith(("avc", "h264"))

    rows = {}
    for f in video:
        silent = f.get("acodec") == "none"
        if f.get("height") and f.get("width"):
            quality = min(f["width"], f["height"])
        elif f.get("height"):
            quality = f["height"]
        else:
            quality = None
        label = f"{quality}p" if quality else {"hd": "HD", "sd": "SD"}.get(f.get("format_id"), "MP4")
        merge = silent and best_audio
        row = {
            "label": label,
            "rank": quality or {"HD": 720, "SD": 360}.get(label, 1),
            "dimensions": f"{f['width']}×{f['height']}" if f.get("width") and f.get("height") else "",
            "size": size_of(f) + (size_of(best_audio) if merge and size_of(f) else 0),
            "compatible": is_h264(f),
            "silent": bool(silent and not best_audio),
            "format": f["format_id"] + (f"+{best_audio['format_id']}" if merge else ""),
            "kind": "video",
            "_order": (is_h264(f), f.get("tbr") or 0),
        }
        if label not in rows or row["_order"] > rows[label]["_order"]:
            rows[label] = row
    out = list(rows.values())
    exact = [r for r in out if r["label"][0].isdigit()]
    if any(r["compatible"] for r in exact):  # HD/SD would be duplicates
        out = exact
    elif exact and len(out) > len(exact):  # HD/SD open everywhere: keep them, plus only the sharper sizes
        out = [r for r in out if r not in exact or r["rank"] > max(x["rank"] for x in out if x not in exact)]
    out.sort(key=lambda r: -r["rank"])

    sound = best_audio or next((f for f in video if f.get("acodec") != "none"), None)
    if sound:
        seconds = info.get("duration") or 0
        out.append({"label": "MP3", "rank": 0, "dimensions": "", "size": int(seconds * 192_000 / 8),
                    "compatible": True, "silent": False, "format": sound["format_id"], "kind": "audio"})
    for i, r in enumerate(out):
        r.pop("_order", None)
        r["id"] = i
    return out


def nice_title(info):
    title = re.sub(r"\s+", " ", info.get("title") or "").strip()
    parts = [p.strip() for p in title.split(" | ")]
    if info.get("extractor_key") != "Instagram" and len(parts) > 1 and re.search(r"\b(views|reactions|comments|shares)\b", parts[0], re.I):
        title = " | ".join(parts[1:])
    return title or "Video"


def file_name(title, option):
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title)
    base = re.sub(r"\s+", " ", base).strip(" .")[:80].strip() or "video"
    return f"{base}.mp3" if option["kind"] == "audio" else f"{base} ({option['label']}).mp4"


# ---------- downloading ----------

def downloads_folder():
    if os.name == "nt":  # people move this folder to another drive, so ask Windows
        import ctypes
        from ctypes import wintypes
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        out = ctypes.c_wchar_p()
        get = ctypes.windll.shell32.SHGetKnownFolderPath
        get.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        if get(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0 and out.value:
            return Path(out.value)
    return Path.home() / "Downloads"


def move_to_downloads(path, name):
    folder = mine.folder(downloads_folder())
    folder.mkdir(parents=True, exist_ok=True)
    with lock:
        target, n = folder / name, 2
        while target.exists():
            target = folder / f"{Path(name).stem} - {n}{Path(name).suffix}"
            n += 1
        target.touch()  # hold the name while the file is copied
    try:
        try:
            os.replace(path, target)
        except OSError:  # Downloads is on another drive
            shutil.copyfile(path, target)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return target


def run_job(job, info, option):
    folder = WORK / job["id"]
    folder.mkdir()
    parts = {}

    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        if d.get("downloaded_bytes", 0) > MAX_FILE_MB * 1024 * 1024:
            raise Problem("too_big")
        parts[d.get("filename")] = (d.get("downloaded_bytes") or total, total)
        whole = max(sum(t for _, t in parts.values()), option["size"] if option["kind"] == "video" else 0)
        job.update(done=int(sum(b for b, _ in parts.values())), total=int(whole))
        if whole:
            job["percent"] = max(job["percent"], min(97, int(100 * sum(b for b, _ in parts.values()) / whole)))

    try:
        job["state"] = "downloading"
        opts = ydl_options(
            format=option["format"], outtmpl=str(folder / "media.%(ext)s"), merge_output_format="mp4",
            max_filesize=MAX_FILE_MB * 1024 * 1024, progress_hooks=[hook],
            postprocessor_hooks=[lambda d: job.update(state="finishing")], allow_unplayable_formats=False)
        with yt_dlp.YoutubeDL(opts) as ydl:
            # Leftovers of the default format choice would override the chosen one.
            fresh = {k: v for k, v in info.items() if k not in ("requested_formats", "requested_downloads")}
            ydl.process_ie_result(copy.deepcopy(fresh), download=True)
        files = sorted((p for p in folder.iterdir() if p.stem == "media" and p.suffix != ".part"),
                       key=lambda p: p.stat().st_size)
        if not files:
            raise Problem("too_big")
        path = files[-1]
        if option["kind"] == "audio":
            job["state"] = "finishing"
            mp3 = folder / "sound.mp3"
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(path), "-vn", "-b:a", "192k", str(mp3)],
                           check=True, stdin=subprocess.DEVNULL, timeout=900, creationflags=NO_WINDOW)
            path.unlink()
            path = mp3
        if DESKTOP:
            path = move_to_downloads(path, job["name"])
            shutil.rmtree(folder, ignore_errors=True)
        size = path.stat().st_size
        if DESKTOP:
            mine.add(job["title"], option["label"], path, size)
            mine.tell("Saved", job["title"])
            if mine.settings["open_folder"]:
                desk.reveal(path)
        job.update(path=str(path), size=size, percent=100, state="ready", at=time.time())
    except Exception as e:  # noqa: BLE001 - every failure must reach the page
        log.warning("download failed: %s (%s)", explain(e), str(e)[:300])
        shutil.rmtree(folder, ignore_errors=True)
        job.update(state="failed", error=explain(e), at=time.time())
        if DESKTOP:
            mine.tell("Download failed", job["title"])


def sweep():
    while True:
        time.sleep(60)
        old = time.time() - KEEP_SECONDS
        with lock:
            for k in [k for k, v in found.items() if v["at"] < old]:
                del found[k]
            for k in [k for k, v in jobs.items() if v["at"] < old and v["state"] in ("ready", "failed")]:
                del jobs[k]
                shutil.rmtree(WORK / k, ignore_errors=True)
            for k in [k for k, v in hits.items() if not v or v[-1] < old]:
                del hits[k]


def too_many(ip):
    now = time.time()
    with lock:
        q = hits[ip]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= SEARCHES_PER_MINUTE:
            return True
        q.append(now)
    return False


# ---------- routes ----------

@app.before_request
def own_page_only():
    """The installed app answers only its own window, not other websites open on this PC."""
    if DESKTOP and request.host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        abort(403)


@app.get("/")
def home():
    return render_template("index.html", app_name=APP_NAME, desktop=DESKTOP,
                           version=updates.version if DESKTOP else "")


@app.get("/api/ping")
def ping():
    return jsonify(app="facebook-video-downloader", engine=yt_dlp.version.__version__)


@app.post("/api/find")
def find():
    if too_many(request.remote_addr):
        return jsonify(error="slow_down"), 429
    try:
        url = resolve(clean_link((request.get_json(silent=True) or {}).get("url")))
        log.info("video link: %s%s", "instagram " if is_instagram(url) else "", urlparse(url).path)
        result = extract(url)
        entries = [e for e in (result.get("entries") or [result]) if e]
        videos = []
        if is_instagram(url):  # a post can hold many videos, and each one is looked into
            list(lookers.map(lambda e: complete_instagram(e, result), entries[:20]))
        for info in entries[:20]:
            measure(info)
            options = options_for(info)
            if not any(o["kind"] == "video" for o in options):
                continue
            token = uuid.uuid4().hex
            with lock:
                found[token] = {"at": time.time(), "info": info, "options": options}
            videos.append({
                "token": token, "title": nice_title(info), "uploader": info.get("uploader") or "",
                "duration": info.get("duration") or 0, "thumbnail": info.get("thumbnail") or "",
                "options": [{k: o[k] for k in ("id", "label", "dimensions", "size", "compatible", "silent", "kind")}
                            for o in options]})
        if not videos:
            raise Problem("not_found")
        return jsonify(videos=videos)
    except Exception as e:  # noqa: BLE001
        log.warning("search failed: %s (%s)", explain(e), str(e)[:300])
        return jsonify(error=explain(e)), 422


@app.post("/api/download")
def download():
    body = request.get_json(silent=True) or {}
    item = found.get(str(body.get("token")))
    if not item:
        return jsonify(error="expired"), 410
    option = next((o for o in item["options"] if o["id"] == body.get("option")), None)
    if not option:
        return jsonify(error="expired"), 400
    job = {"id": uuid.uuid4().hex, "at": time.time(), "state": "waiting", "percent": 0, "path": None, "size": 0,
           "error": None, "done": 0, "total": 0, "title": nice_title(item["info"]), "label": option["label"],
           "name": file_name(nice_title(item["info"]), option)}
    with lock:
        if working() >= 20:
            return jsonify(error="slow_down"), 429
        jobs[job["id"]] = job
    pool.submit(run_job, job, item["info"], option)
    return jsonify(id=job["id"])


@app.get("/api/job/<job_id>")
def job_status(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify(error="expired"), 404
    return jsonify({k: job[k] for k in ("state", "percent", "size", "error", "name", "done", "total")})


@app.get("/api/file/<job_id>")
def job_file(job_id):
    job = jobs.get(job_id)
    if not job or job["state"] != "ready":
        return jsonify(error="expired"), 404
    return send_file(job["path"], as_attachment=True, download_name=job["name"])


@app.get("/api/update")
def update_status():
    return jsonify(updates.status if DESKTOP else {"state": "none"})


@app.post("/api/update")
def update_now():
    request.get_json()  # other websites can't send JSON here
    problem = updates.install() if DESKTOP else "none"
    return (jsonify(error=problem), 409) if problem else jsonify(ok=True)


@app.post("/api/update/check")
def update_check():
    request.get_json()
    if DESKTOP:
        updates.check()
    return update_status()


# ---------- only in the installed app ----------
# Every change is a POST with JSON: other websites open on this PC can't send that here.

def show(path):
    if not path or not os.path.exists(path):
        return jsonify(error="moved"), 404
    desk.reveal(path)
    return jsonify(ok=True)


@app.post("/api/show/<job_id>")
def show_in_folder(job_id):
    request.get_json()
    job = jobs.get(job_id)
    return show(job["path"] if DESKTOP and job and job["state"] == "ready" else None)


@app.post("/api/downloads/show/<file_id>")
def show_saved(file_id):
    request.get_json()
    return show(mine.path_of(file_id) if DESKTOP else None)


@app.get("/api/downloads")
def saved_files():
    return jsonify(files=mine.listed() if DESKTOP else [])


@app.post("/api/downloads/clear")
def clear_saved():
    request.get_json()
    if DESKTOP:
        mine.clear()
    return jsonify(files=[])


def all_settings():
    folder = mine.folder(downloads_folder())
    return jsonify({**mine.settings, "folder": str(folder), "startup": desk.starts_with_windows()})


@app.get("/api/settings")
def settings():
    return all_settings() if DESKTOP else jsonify({})


@app.post("/api/settings")
def change_setting():
    body = request.get_json()
    if not DESKTOP or not mine.change(body.get("key"), body.get("value")):
        return jsonify(error="changed"), 400
    return all_settings()


@app.post("/api/folder/<action>")
def folder_action(action):
    request.get_json()
    if not DESKTOP or action not in ("pick", "open"):
        return jsonify(error="changed"), 400
    if action == "open":
        desk.open_folder(str(mine.folder(downloads_folder())))
    else:
        chosen = desk.pick_folder(DATA)
        if chosen:
            mine.put("folder", chosen)
    return all_settings()


@app.post("/api/copied")
def copied():
    request.get_json()
    return jsonify(text=desk.copied_text() if DESKTOP else "")


@app.get("/api/events")
def events():
    if not DESKTOP:
        return jsonify(last=0, events=[], keep=False, working=0)
    last, news = mine.news(request.args.get("after", 0, int))
    return jsonify(last=last, events=news, keep=mine.settings["keep"], working=working())


threading.Thread(target=sweep, daemon=True).start()
if DESKTOP:
    threading.Thread(target=engine.update, args=(DATA, yt_dlp.version.__version__, log), daemon=True).start()
    updates.start()

if __name__ == "__main__":
    import atexit
    import webbrowser

    from waitress import serve

    atexit.register(shutil.rmtree, WORK, ignore_errors=True)
    log.info("started, engine %s", yt_dlp.version.__version__)
    print(f"\n  {APP_NAME} is running: http://localhost:{PORT}\n  Close this window to stop it.\n")
    if HOST == "127.0.0.1" and os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.2, webbrowser.open, [f"http://localhost:{PORT}"]).start()
    serve(app, host=HOST, port=PORT, threads=12)
