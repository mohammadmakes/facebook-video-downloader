"""What only the installed app has: settings, the list of saved files, news for the
icon beside the clock, and the Windows folder window."""
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

QUALITIES = ("easy", "best", "small", "mp3")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "FacebookVideoDownloader"


class Desk:
    def __init__(self, data):
        self.data = data
        self.lock = threading.RLock()
        self.settings = {"folder": "", "quality": "easy", "open_folder": False, "paste": True, "keep": True}
        saved = self._read("settings.json", {})
        self.settings.update({k: v for k, v in saved.items()
                              if k in self.settings and type(v) is type(self.settings[k])})
        self.files = [f for f in self._read("downloads.json", [])
                      if isinstance(f, dict) and {"id", "title", "label", "path", "size", "at"} <= f.keys()]
        self.events, self.last = [], 0

    def _read(self, name, otherwise):
        try:
            value = json.loads((self.data / name).read_text(encoding="utf-8"))
            return value if type(value) is type(otherwise) else otherwise
        except (OSError, ValueError):
            return otherwise

    def _write(self, name, value):
        new = self.data / (name + ".new")
        new.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.replace(new, self.data / name)

    # --- settings ---

    def change(self, key, value):
        if key == "startup" and isinstance(value, bool):
            set_startup(value)
            return True
        if key == "quality":
            if value not in QUALITIES:
                return False
        elif key not in ("open_folder", "paste", "keep") or not isinstance(value, bool):
            return False
        self.put(key, value)
        return True

    def put(self, key, value):
        with self.lock:
            self.settings[key] = value
            self._write("settings.json", self.settings)

    def folder(self, usual):
        chosen = self.settings["folder"]
        return Path(chosen) if chosen and Path(chosen).is_dir() else usual

    # --- saved files ---

    def add(self, title, label, path, size):
        with self.lock:
            self.files.insert(0, {"id": uuid.uuid4().hex, "title": title, "label": label, "path": str(path),
                                  "size": size, "at": int(time.time())})
            del self.files[500:]
            self._write("downloads.json", self.files)

    def listed(self):
        with self.lock:
            return [{**{k: f[k] for k in ("id", "title", "label", "size", "at")}, "there": os.path.exists(f["path"])}
                    for f in self.files[:200]]

    def path_of(self, file_id):
        with self.lock:
            return next((f["path"] for f in self.files if f["id"] == file_id), None)

    def clear(self):
        with self.lock:
            self.files = []
            self._write("downloads.json", self.files)

    # --- news ---

    def tell(self, title, text):
        with self.lock:
            self.last += 1
            self.events = [*self.events[-20:], {"n": self.last, "title": title, "text": text[:200]}]

    def news(self, after):
        with self.lock:
            return self.last, [{"title": e["title"], "text": e["text"]} for e in self.events if e["n"] > after]


def reveal(path):
    if os.name == "nt":  # 0x01000000: may outlive the app
        subprocess.Popen(f'explorer.exe /select,"{path}"', creationflags=0x01000000)


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)  # noqa: S606


clipboard = threading.Lock()  # two reads at once free the text under each other and crash the app


def copied_text():
    """What the person last copied. Read here because the web window would ask for permission at every start."""
    if os.name != "nt":
        return ""
    with clipboard:
        return _copied_text()


def _copied_text():
    import ctypes as c
    user, kernel = c.WinDLL("user32"), c.WinDLL("kernel32")
    user.OpenClipboard.argtypes = [c.c_void_p]
    user.GetClipboardData.restype = kernel.GlobalLock.restype = c.c_void_p
    kernel.GlobalLock.argtypes = kernel.GlobalUnlock.argtypes = kernel.GlobalSize.argtypes = [c.c_void_p]
    kernel.GlobalSize.restype = c.c_size_t
    for _ in range(8):  # another program may be using it for a moment
        if user.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        handle = user.GetClipboardData(13)  # CF_UNICODETEXT
        place = kernel.GlobalLock(handle) if handle else None
        if not place:
            return ""
        try:
            letters = min(kernel.GlobalSize(handle) // 2, 4000)
            return c.string_at(place, letters * 2).decode("utf-16-le", "ignore").split("\0")[0].strip()
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()


# --- start with Windows ---

def starts_with_windows():
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except OSError:
        return False


def set_startup(on):
    exe = os.environ.get("APP_EXE")
    if os.name != "nt" or not exe:
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, f'"{exe}" -background')
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


# --- the Windows "Select folder" window ---

PICKER = r'''
import ctypes as c, sys, uuid
ole, user = c.OleDLL("ole32"), c.WinDLL("user32")
def guid(s): return (c.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)
def method(obj, index, *types):
    table = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
    return lambda *a: c.WINFUNCTYPE(c.HRESULT, c.c_void_p, *types)(table[index])(obj, *a)
ole.CoInitializeEx(None, 2)
try: user.SetProcessDPIAware()
except Exception: pass
dialog = c.c_void_p()
ole.CoCreateInstance(guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7"), None, 1, guid("D57C7288-D4AD-4768-BE02-9D969532D960"), c.byref(dialog))
method(dialog, 9, c.c_uint)(0x20 | 0x40 | 0x800)          # SetOptions: folders, real paths, must exist
method(dialog, 17, c.c_wchar_p)("Save videos to")          # SetTitle
user.FindWindowW.restype = c.c_void_p
owner = user.FindWindowW("FacebookVideoDownloaderWindow", None)
try: method(dialog, 3, c.c_void_p)(owner)                  # Show
except OSError: sys.exit(3)                                # cancelled
item, name = c.c_void_p(), c.c_wchar_p()
method(dialog, 20, c.POINTER(c.c_void_p))(c.byref(item))   # GetResult
method(item, 5, c.c_uint, c.POINTER(c.c_wchar_p))(0x80058000, c.byref(name))  # GetDisplayName: path
open(sys.argv[1], "w", encoding="utf-8").write(name.value)
'''


def pick_folder(data):
    """Runs in a process of its own: a window with a message loop doesn't belong in a web server."""
    if os.name != "nt":
        return None
    answer = data / f"folder-{uuid.uuid4().hex}.txt"
    try:
        subprocess.run([sys.executable, "-I", "-c", PICKER, str(answer)], check=False)
        folder = answer.read_text(encoding="utf-8").strip()
        return folder if folder and os.path.isdir(folder) else None
    except OSError:
        return None
    finally:
        answer.unlink(missing_ok=True)
