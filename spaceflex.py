"""
Fettle - premium PC optimizer with Game Mode (Windows)
(the repo, exe, config folder and updater keep their original SpaceFlex names so
existing installs, licences and settings carry over)
Requires: pip install psutil customtkinter pillow
Build:    python release.py --dry-run  (or python -m PyInstaller --noconfirm SpaceFlex.spec;
          the spec bundles customtkinter, psutil, spaceflex.ico, assets/preview.jpg and
          assets/CREDITS.md)
Preview:  the Display page ships with a real SuperTuxKart screenshot (CC BY 3.0, see
          assets/CREDITS.md). Drop a photo named preview.jpg next to spaceflex.py (or the
          built .exe), or in an "assets" folder beside it, to use your own instead.
Dev:      python spaceflex.py --dev    (adds the DEV TOOLS page; never ship a build using it)
"""
import ctypes
import glob
import hashlib
import hmac
import json
import locale
import math
import os
import platform
import queue
import random
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from tkinter import filedialog, messagebox

import customtkinter as ctk
import psutil
from PIL import Image, ImageDraw, ImageTk, ImageFilter, ImageChops

try:
    import winreg
except ImportError:
    winreg = None

APP_NAME = "Fettle"
APP_TAGLINE = "PRECISION SYSTEM TUNING"
LEGACY_NAME = "SpaceFlex"        # repo/exe/config/registry identity; see AGENTS.md
APP_VERSION = "2.9.7"

# Compatibility identity: these strings are install data, not branding. Settings, licences,
# trial anchors, the undo journal, the mutex, power-plan detection and support paths all
# depend on them. tools/licence_gate_test.py rewrites APP_KEY and the mutex in its temp copy.
# Keep every value byte-for-byte when working on the Fettle name.
LEGACY_PLAN_NAME = f"{LEGACY_NAME} High Performance"
LEGACY_APP_KEY = rf"Software\{LEGACY_NAME}"
LEGACY_MUTEX = rf"Local\{LEGACY_NAME}_instance"
LEGACY_LOG_NAME = "spaceflex.log"

# --- design system ---------------------------------------------------------
# near-black ground, one ember accent, a cool steel secondary for contrast.
BG, PANEL, BORDER = "#07080a", "#0e1116", "#20242c"
TEXT, MUTED, ACCENT, ALERT = "#eef0f3", "#7f8896", "#ff6a2b", "#ff4155"
EMPTY, LINE2 = "#171b22", "#6e9bff"
TRACK = "#1d232c"
ACCENT_HI, INK = "#ff8f57", "#0a0b0d"
EMBER_DIM, FIELD = "#3a2017", "#0a0c10"
ACTIVE, GHOST, BAR_BG = "#151a21", "#161b23", "#050607"
CPU_FILL, MEM_FILL = "#26130b", "#0f1726"
RADIUS, RADIUS_S = 10, 6

# the UI is set in Segoe UI; numeric tables keep a monospaced face. MONO* are the
# historical names the rest of the file uses, now pointing at the UI face.
MONO, MONO_S, MONO_B = ("Segoe UI", 12), ("Segoe UI", 10), ("Segoe UI", 12, "bold")
DATA, DATA_S = ("Consolas", 11), ("Consolas", 9)
DISPLAY = ("Segoe UI", 26, "bold")
WORDMARK = ("Segoe UI", 20, "bold")
GHOST_FONT = ("Segoe UI", 48, "bold")
EYEBROW = ("Segoe UI", 8, "bold")
NOWIN = 0x08000000
TICK_MS = 2000                        # OVERVIEW refresh; the CPU sample spans one whole tick

ctk.set_appearance_mode("dark")


# ------------------------------------------------------------ helpers
def fmt(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def fsize(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def collect(paths):
    out = []
    for p in paths:
        if not p:
            continue
        if "*" in p:
            out += [f for f in glob.glob(p) if os.path.isfile(f)]
        elif os.path.isdir(p):
            for dp, _d, fs in os.walk(p, onerror=lambda e: None):
                out += [os.path.join(dp, f) for f in fs]
    return out


LOCAL = os.environ.get("LOCALAPPDATA", "")
WINDIR = os.environ.get("SystemRoot", r"C:\Windows")
TARGETS = {
    "User temp files": [os.environ.get("TEMP", "")],
    "Windows temp files": [os.path.join(WINDIR, "Temp")],
    "Thumbnail cache": [os.path.join(LOCAL, r"Microsoft\Windows\Explorer\thumbcache_*.db")],
    "Internet cache": [os.path.join(LOCAL, r"Microsoft\Windows\INetCache")],
    "Chrome cache": [os.path.join(LOCAL, r"Google\Chrome\User Data\Default\Cache\Cache_Data")],
    "Edge cache": [os.path.join(LOCAL, r"Microsoft\Edge\User Data\Default\Cache\Cache_Data")],
}
RECYCLE = "Recycle Bin"


class RBInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("size", ctypes.c_int64), ("items", ctypes.c_int64)]


def recycle_size():
    """Bytes held by the Recycle Bin, or None when the shell cannot report it.

    A genuinely empty bin and a failed query both used to come back as 0, so the CLEANER
    page showed "0 B" whether it had measured nothing or could not measure at all.
    """
    try:
        i = RBInfo()
        i.cbSize = ctypes.sizeof(i)
        rc = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(i))
        if rc != 0:                 # S_OK is 0; anything else means the query failed
            return None
        return int(i.size)
    except Exception:
        return None


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
HIVES = [("CURRENT USER", "HKEY_CURRENT_USER"), ("ALL USERS", "HKEY_LOCAL_MACHINE")]


def list_startup():
    items = []
    if not winreg:
        return items
    for scope, hn in HIVES:
        hive = getattr(winreg, hn)
        try:
            with winreg.OpenKey(hive, RUN_KEY) as k:
                i = 0
                while True:
                    try:
                        name = winreg.EnumValue(k, i)[0]
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(hive, APPROVED) as ak:
                            on = winreg.QueryValueEx(ak, name)[0][0] % 2 == 0
                    except OSError:
                        on = True
                    items.append((name, scope, hn, on))
        except OSError:
            pass
    return items


# A StartupApproved\Run value is a 12-byte REG_BINARY: byte 0 is the on/off state the
# registry and Task Manager read (even = enabled, odd = disabled), the rest is padding.
# This writes that state byte plus 11 zero bytes - an app-owned flag in a documented key,
# not a copy of Windows' own timestamp bytes for a disabled item.
def set_startup(hn, name, on):
    with winreg.CreateKeyEx(getattr(winreg, hn), APPROVED, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, (b"\x02" if on else b"\x03") + b"\x00" * 11)


def startup_display_name(name):
    """The app's own Run value keeps the legacy name; show it as the product name."""
    return APP_NAME if name == LEGACY_NAME else name


HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
# legacy id: power plans created by earlier builds carry this marker, so renaming it
# would strand every machine that already has the plan applied
PLAN_NAME = LEGACY_PLAN_NAME

# ------------------------------------------------------------ background apps
# The BACKGROUND page can only close processes listed here. Anything that is not
# on this list is never offered, and Windows/driver processes are filtered out of
# the "heavy apps" section even if they somehow appear.
# name (no .exe): (label, group, ticked by default)
STOPPABLE = {
    # launchers - pointless while you are not gaming
    "steam": ("Steam", "LAUNCHER", True),
    "steamwebhelper": ("Steam", "LAUNCHER", True),
    "gameoverlayui": ("Steam", "LAUNCHER", True),
    "epicgameslauncher": ("Epic Games", "LAUNCHER", True),
    "epicwebhelper": ("Epic Games", "LAUNCHER", True),
    "battle.net": ("Battle.net", "LAUNCHER", True),
    "riotclientservices": ("Riot Client", "LAUNCHER", True),
    "riotclientux": ("Riot Client", "LAUNCHER", True),
    "riotclientcrashhandler": ("Riot Client", "LAUNCHER", True),
    "eadesktop": ("EA app", "LAUNCHER", True),
    "eabackgroundservice": ("EA app", "LAUNCHER", True),
    "origin": ("EA app", "LAUNCHER", True),
    "ubisoftconnect": ("Ubisoft Connect", "LAUNCHER", True),
    "ubisoftconnectwebhelper": ("Ubisoft Connect", "LAUNCHER", True),
    "galaxyclient": ("GOG Galaxy", "LAUNCHER", True),
    "galaxyclienthelper": ("GOG Galaxy", "LAUNCHER", True),
    "rockstargameslauncher": ("Rockstar Games", "LAUNCHER", True),
    "amazongames": ("Amazon Games", "LAUNCHER", True),
    "itch": ("itch.io", "LAUNCHER", True),
    "heroic": ("Heroic", "LAUNCHER", True),
    "playnite.desktopapp": ("Playnite", "LAUNCHER", True),
    "playnite.fullscreenapp": ("Playnite", "LAUNCHER", True),
    "xboxpcapp": ("Xbox app", "LAUNCHER", True),
    "overwolf": ("Overwolf", "LAUNCHER", True),
    "overwolfbrowser": ("Overwolf", "LAUNCHER", True),
    # updaters and telemetry
    "googleupdate": ("Google Update", "UPDATER", True),
    "googleupdateonetime": ("Google Update", "UPDATER", True),
    "googlecrashhandler": ("Google Update", "UPDATER", True),
    "googlecrashhandler64": ("Google Update", "UPDATER", True),
    "microsoftedgeupdate": ("Edge Update", "UPDATER", True),
    "microsoftedgeupdatem": ("Edge Update", "UPDATER", True),
    "adobearm": ("Adobe Updater", "UPDATER", True),
    "ccxprocess": ("Adobe Creative Cloud", "UPDATER", True),
    "jusched": ("Java Updater", "UPDATER", True),
    "officeclicktorun": ("Office Click-to-Run", "UPDATER", True),
    "nvidia web helper": ("GeForce Experience", "UPDATER", True),
    # chat and media - only if you are not using them
    "discord": ("Discord", "CHAT", False),
    "discordcanary": ("Discord", "CHAT", False),
    "discordptb": ("Discord", "CHAT", False),
    "slack": ("Slack", "CHAT", False),
    "telegram": ("Telegram", "CHAT", False),
    "whatsapp": ("WhatsApp", "CHAT", False),
    "zoom": ("Zoom", "CHAT", False),
    "teams": ("Teams", "CHAT", False),
    "ms-teams": ("Teams", "CHAT", False),
    "skype": ("Skype", "CHAT", False),
    "spotify": ("Spotify", "MEDIA", False),
    "tidal": ("TIDAL", "MEDIA", False),
    # hardware software - closing may turn off RGB, fan curves or macro keys
    "icue": ("Corsair iCUE", "VENDOR", False),
    "armourycrate": ("Armoury Crate", "VENDOR", False),
    "asusupdatechecker": ("Armoury Crate", "VENDOR", False),
    "razercentral": ("Razer Central", "VENDOR", False),
    "razer synapse": ("Razer Synapse", "VENDOR", False),
    "logioptionsplus": ("Logitech Options+", "VENDOR", False),
    # sync - closing stops the folder syncing until you reopen it
    "onedrive": ("OneDrive", "SYNC", False),
    "dropbox": ("Dropbox", "SYNC", False),
    "googledrivefs": ("Google Drive", "SYNC", False),
}

# Groups that never start ticked: closing hardware software can drop fan curves, RGB or macro
# keys, and closing a sync client pauses syncing until it is reopened. You can still tick them.
OPT_IN_GROUPS = ("VENDOR", "SYNC")


def stoppable_by_label():
    """label -> the process names (.exe) that make up that app, for GAME MODE and PROFILES."""
    out = {}
    for key, (label, _group, _default) in STOPPABLE.items():
        exe = key if key.endswith(".exe") else key + ".exe"
        names = out.setdefault(label, [])
        if exe not in names:
            names.append(exe)
    return {label: sorted(names) for label, names in out.items()}


# Never offered: shell, security and system plumbing.
PROTECTED = {
    "system", "idle", "registry", "memory compression", "smss", "csrss", "wininit", "winlogon",
    "services", "lsass", "lsaiso", "svchost", "dwm", "explorer", "fontdrvhost", "ctfmon",
    "sihost", "taskhostw", "audiodg", "spoolsv", "searchhost", "searchindexer", "searchapp",
    "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "runtimebroker",
    "applicationframehost", "lockapp", "taskmgr", "msmpeng", "nissrv", "securityhealthservice",
    "securityhealthsystray", "smartscreen", "sppsvc", "wudfhost", "conhost", "dllhost",
    "backgroundtaskhost", "widgets", "widgetservice", "phoneexperiencehost", "yourphone",
    "sechealthui", "securityhealthui", "msedgewebview2", "gamebar", "gamebarftserver",
    "xboxgamebarwidgets", "nvidia overlay", "nvidia share", "nvcontainer", "nvsphelper64",
    "spaceflex", "python", "pythonw",
}


def _proc_key(p):
    name = (p.info.get("name") or "").lower()
    return name[:-4] if name.endswith(".exe") else name


def _proc_ram(p):
    mi = p.info.get("memory_info")
    return int(mi.rss) if mi else 0


def scan_closeable():
    """Running apps that match STOPPABLE, grouped per app."""
    me = os.getpid()
    base = os.path.abspath(sys.executable).lower()
    groups = {}
    for p in psutil.process_iter(["pid", "name", "memory_info", "exe"]):
        try:
            entry = STOPPABLE.get(_proc_key(p))
            if not entry or p.info["pid"] == me:
                continue
            exe = str(p.info.get("exe") or "")
            if exe and os.path.abspath(exe).lower() == base:
                continue
            label, group, default = entry
            g = groups.get(label)
            if not g:
                g = groups[label] = {"label": label, "group": group, "default": default,
                                     "pids": [], "ram": 0}
            g["pids"].append(p.info["pid"])
            g["ram"] += _proc_ram(p)
        except (psutil.Error, OSError):
            continue
    return sorted(groups.values(), key=lambda g: (-g["ram"], g["label"]))


def scan_heavy(skip_labels=(), limit=10, floor=150 * 1024 * 1024):
    """Big user apps that are not on the safe list, grouped per process name."""
    me, parent = os.getpid(), os.getppid()
    base = os.path.abspath(sys.executable).lower()
    root = os.path.abspath(os.environ.get("SystemRoot") or r"C:\Windows").lower()
    skip = {s.lower() for s in skip_labels}
    found = {}
    for p in psutil.process_iter(["pid", "name", "memory_info", "exe", "username"]):
        try:
            key = _proc_key(p)
            pid = p.info["pid"]
            if not key or pid in (me, parent) or key in PROTECTED or key in skip:
                continue
            ram = _proc_ram(p)
            if ram < floor:
                continue
            user = str(p.info.get("username") or "").upper()
            if user.endswith(("SYSTEM", "LOCAL SERVICE", "NETWORK SERVICE")):
                continue
            exe = str(p.info.get("exe") or "")
            if not exe:
                continue
            path = os.path.abspath(exe).lower()
            if path == base or path.startswith(root + os.sep):
                continue
            g = found.get(key)
            if not g:
                g = found[key] = {"label": key + ".exe", "group": "APP", "default": False,
                                  "pids": [], "ram": 0}
            g["pids"].append(pid)
            g["ram"] += ram
        except (psutil.Error, OSError):
            continue
    out = sorted(found.values(), key=lambda g: -g["ram"])
    return out[:limit]


def top_consumers(limit=5):
    """Heaviest processes by resident memory, biggest first. Safe to run off the Tk thread."""
    use = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name = p.info.get("name") or "-"
            use[name] = use.get(name, 0) + int(p.info["memory_info"].rss)
        except (psutil.Error, OSError, TypeError):
            continue
    return sorted(use.items(), key=lambda x: -x[1])[:limit]


def cpu_busy_percent(prev, now):
    """System-wide CPU utilization between two psutil.cpu_times() samples.

    psutil 7 caches its non-blocking cpu_percent() per thread ident, and every scan runs on
    a fresh worker thread, so calling it there reads a cold cache and reports 0.0. Keeping
    the previous sample on the app makes the window exactly one tick, whatever thread takes
    it. Negative field deltas are trimmed the way psutil trims them: the CPU counters can
    go backwards on Windows.
    """
    delta = {f: max(0.0, getattr(now, f) - getattr(prev, f)) for f in now._fields}
    total = sum(delta.values()) - delta.get("guest", 0.0) - delta.get("guest_nice", 0.0)
    if total <= 0:
        return 0.0
    idle = delta.get("idle", 0.0) + delta.get("iowait", 0.0)
    return round((total - idle) / total * 100.0, 1)


def powercfg(*args):
    return subprocess.run(["powercfg", *args], capture_output=True, text=True, creationflags=NOWIN)


def find_guid(text):
    return next((t for t in text.split() if len(t) == 36 and t.count("-") == 4), None)


def find_plan(needle):
    """GUID of the first listed scheme whose name contains needle (any case), or None.

    Only schemes currently in use are listed, so this cannot find a copy that was left
    behind by RESTORE - remembered_plan() covers that case.
    """
    needle = needle.lower()
    out = (powercfg("-list").stdout or "").replace("\x00", "")
    for line in out.splitlines():
        if needle in line.lower():
            guid = find_guid(line)
            if guid:
                return guid
    return None


def remembered_plan():
    """GUID of the High Performance copy an earlier click made, or None.

    powercfg only lists a scheme while it is in use, so the copy a RESTORE left behind is
    invisible to a name scan; its GUID is remembered instead.
    """
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_KEY) as k:
            return winreg.QueryValueEx(k, "plan")[0] or None
    except OSError:
        return None


def remember_plan(guid):
    if winreg is None:
        return
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APP_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "plan", 0, winreg.REG_SZ, guid)
    except OSError:
        pass            # the plan still works; the next click would just copy once more


def is_high_performance(guid, name):
    """True for the stock High Performance scheme or our own renamed copy of it."""
    return bool(guid) and (guid.lower() == HIGH_PERF or "high performance" in (name or "").lower())


def set_high_performance():
    """Switch to High Performance, copy the stock scheme at most once, report the truth.

    True only when Windows is actually running a High Performance plan afterwards. On
    machines that hide or lack the stock scheme, the copy an earlier click made is reused
    instead of adding another scheme every time.
    """
    guid, name = active_power_plan()
    if is_high_performance(guid, name):
        return True                         # already applied - nothing to copy
    if powercfg("/setactive", HIGH_PERF).returncode == 0:
        return True
    # the copy an earlier click created: its GUID is remembered, because the list above
    # cannot show it once RESTORE switched away, and it is renamed because the stock name
    # is localized and cannot be matched on a non-English Windows
    for known in (remembered_plan(), find_plan(PLAN_NAME)):
        if known and powercfg("/setactive", known).returncode == 0:
            return True
    copy = find_guid(powercfg("-duplicatescheme", HIGH_PERF).stdout or "")
    if not copy:
        return False
    powercfg("-changename", copy, PLAN_NAME)
    remember_plan(copy)
    return powercfg("/setactive", copy).returncode == 0


def set_windows_game_mode(on):
    """True/False sets it, None deletes the value so the Windows default applies again.

    Returns True when the registry now holds the requested state.
    """
    if not winreg:
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar") as k:
            if on is None:
                try:
                    winreg.DeleteValue(k, "AutoGameModeEnabled")
                except OSError:
                    pass        # was never set - nothing to undo, and that is the goal
            else:
                winreg.SetValueEx(k, "AutoGameModeEnabled", 0, winreg.REG_DWORD, int(bool(on)))
        return True
    except OSError:
        return False


def active_power_plan():
    """(guid, friendly name) of the scheme Windows is running, or ("", "") if unknown."""
    try:
        out = powercfg("/getactivescheme").stdout or ""
    except Exception:
        return "", ""
    guid = find_guid(out)
    if not guid:
        return "", ""
    name = out
    if "(" in out and ")" in out:
        name = out[out.find("(") + 1:out.rfind(")")]
    return guid, name.strip()


def game_mode_state():
    """True/False as Windows has it stored, or None when it was never set."""
    if not winreg:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar") as k:
            return bool(winreg.QueryValueEx(k, "AutoGameModeEnabled")[0])
    except OSError:
        return None


# ---- profiles + benchmark helpers
# legacy paths on purpose: settings, licences, trial anchors and the undo journal all
# live here, and the updater replaces SpaceFlex.exe in place
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), LEGACY_NAME)
APP_KEY = LEGACY_APP_KEY            # HKCU key for our own state: trial anchors, plan copy
PROFILE_FILE = os.path.join(CONFIG_DIR, "profiles.json")
TEMPLATES = {"Fortnite": "FortniteClient-Win64-Shipping.exe", "Roblox": "RobloxPlayerBeta.exe",
             "Valorant": "VALORANT-Win64-Shipping.exe", "Counter-Strike 2": "cs2.exe",
             "Minecraft (Java)": "javaw.exe", "League of Legends": "League of Legends.exe"}

# Image names shared by many unrelated programs. A profile watching one of these cannot be
# confirmed by name alone, so AUTO applies it and says so instead of pretending it knows.
GENERIC_NAMES = {"javaw.exe", "java.exe", "python.exe", "pythonw.exe"}


# ---- single instance
# journal.json and profiles.json are whole-file rewrites built from a read, so the autostart
# copy and a manual launch can each write over the other's records. One named mutex per login
# session keeps a second copy from starting at all; a manual launch is told why nothing opened.
INSTANCE_MUTEX = None
ERROR_ALREADY_EXISTS = 183


def claim_single_instance(name=LEGACY_MUTEX):   # legacy mutex name
    """True when this process owns the app's mutex, False when another copy already does."""
    global INSTANCE_MUTEX
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k32.CreateMutexW(None, False, name)
        if not h:
            return True                 # cannot tell who is running - do not stop the app
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(h)
            return False
        INSTANCE_MUTEX = h              # held open for the life of the process, and no longer
        return True
    except Exception:
        return True


# ---- JSON files that survive a crash
# profiles.json and settings.json are whole-file rewrites. A crash mid-write used to leave a
# truncated file behind, and an unreadable file used to be set aside over the last good copy.
# Both now write a temp file, fsync it, keep the previous good contents as .bak and rename
# into place; a file that still cannot be parsed is moved to .bad, which keeps its bytes for
# inspection and cannot clobber the .bak. journal.json keeps its own write path on purpose:
# a .bak there would resurrect undo entries the user already settled.
def _backup_json(path, expected):
    """Copy path to path + ".bak" while it still parses as expected. Best effort."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if not isinstance(json.loads(raw.decode("utf-8")), expected):
            return
        with open(path + ".bak", "wb") as f:
            f.write(raw)
    except (OSError, ValueError, RecursionError):
        pass


def _quarantine(path):
    """Move a file that cannot be parsed to path + ".bad", keeping its bytes to inspect."""
    try:
        os.replace(path, path + ".bad")
    except OSError:
        pass


def _load_json(path, expected, default):
    """Read a JSON value, the last good .bak when the live file is unreadable, else default.

    A missing file returns default without touching the .bak, so deleting it stays a
    deliberate reset. A file that cannot be parsed is moved to path + ".bad", which keeps its
    bytes and cannot replace the .bak.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, expected):
            return data
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError):
        pass
    _quarantine(path)
    try:
        with open(path + ".bak", "r", encoding="utf-8") as f:
            backup = json.load(f)
        if isinstance(backup, expected):
            return backup
    except (OSError, ValueError, RecursionError):
        pass
    return default


def _write_json(path, data, expected):
    """Replace path atomically, keeping its current good contents as .bak."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        _backup_json(path, expected)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)              # leave nothing half-written for the next save
        except OSError:
            pass
        raise


def load_profiles():
    """Saved profiles, the last good profiles.json.bak, else []."""
    return _load_json(PROFILE_FILE, list, [])


def save_profiles(profiles):
    """Write profiles.json atomically, keeping the previous good contents as .bak."""
    _write_json(PROFILE_FILE, profiles, list)


# ---- undo journal
# ACTIVATE records what it is about to change BEFORE it changes anything. That record is what
# lets the next launch offer to put the machine back after a crash, a kill, or the updater's
# relaunch - the in-memory prev_* fields die with the process.
JOURNAL_FILE = os.path.join(CONFIG_DIR, "journal.json")
JOURNAL_MAX = 5
JOURNAL_DAYS = 7


def load_journal():
    """Every record the journal still holds, newest last. Never raises."""
    try:
        with open(JOURNAL_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def save_journal(entries):
    """Replace the journal atomically: a crash mid-write must not destroy the undo record."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = JOURNAL_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)
    os.replace(tmp, JOURNAL_FILE)


def journal_add(items):
    """Record what is about to change. Returns the entry id, or None when it was not saved."""
    if not items:
        return None
    now = time.time()

    def fresh(e):
        # a hand-edited journal must not turn ACTIVATE into a traceback on the Tk thread
        try:
            return now - float(e.get("ts") or 0) < JOURNAL_DAYS * 86400
        except (TypeError, ValueError):
            return False

    entries = [e for e in load_journal() if fresh(e)]
    entry = {"id": f"{int(now)}-{random.randint(1000, 9999)}", "ts": now, "app": APP_VERSION,
             "items": items}
    try:
        save_journal((entries + [entry])[-JOURNAL_MAX:])
    except OSError:
        return None
    return entry["id"]


def journal_items_done(entry_id, kinds=()):
    """Drop the items that were put back. Returns the entry with work left, or None."""
    if not entry_id:
        return None
    pending, keep, changed = None, [], False
    for e in load_journal():
        if e.get("id") != entry_id:
            keep.append(e)
            continue
        items = e.get("items") or []
        left = [i for i in items if i.get("kind") not in kinds]
        if left:
            pending = {**e, "items": left}
            keep.append(pending)
            changed = changed or len(left) != len(items)
        else:
            changed = True             # fully undone - the record goes
    if changed:
        try:
            save_journal(keep)
        except OSError:
            pass                # the offer stays; the next attempt rewrites it
    return pending


def snapshot():
    cpu = psutil.cpu_percent(interval=1)
    return {"free": psutil.virtual_memory().available, "cpu": cpu, "procs": len(psutil.pids())}


def close_processes(names):
    """Terminate matching processes and count only the PIDs that are confirmed gone.

    Matches are pinned to the PIDs seen in one process_iter pass, and when we signal we
    re-verify the image name on the resolved handle so a PID that has been reused by a
    different app since the snapshot is left alone. After signalling, wait_procs is used,
    survivors are killed, and the call returns the number of signalled PIDs that did not
    survive the second wait - never the number of terminate() calls that did not raise.
    """
    wanted = {n.lower() for n in names}
    sent = []
    for p in psutil.process_iter(["pid", "name"]):
        key = (p.info["name"] or "").lower()
        if key not in wanted:
            continue
        try:
            proc = psutil.Process(p.info["pid"])
        except psutil.Error:
            continue
        # re-check the name on the resolved handle so we do not touch a PID that was
        # reused by another app between the snapshot and the signal
        try:
            if (proc.name() or "").lower() not in wanted:
                continue
        except psutil.Error:
            continue
        try:
            proc.terminate()
        except psutil.AccessDenied:
            pass                    # do not claim it - we could not signal it
        except psutil.NoSuchProcess:
            pass                    # it closed in the meantime
        except psutil.Error:
            pass
        else:
            sent.append(proc)
    if not sent:
        return 0
    try:
        _gone, alive = psutil.wait_procs(sent, timeout=2.5)
    except Exception:
        return 0                    # cannot verify -> claim nothing
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    try:
        _gone, alive = psutil.wait_procs(alive, timeout=1.0)
    except Exception:
        pass                        # keep whatever is still running; do not overstate
    return len(sent) - len(alive)


def set_priority(name):
    """Set high priority on processes whose image name matches *name*.

    Each match is pinned to a psutil.Process handle from the same process_iter snapshot,
    so the nice() call is applied to the same process that was matched, closing the
    lookup-to-action window for processes that exit and respawn under the same name.
    Returns the number of processes successfully set.
    """
    name = name.lower()
    hit = 0
    for p in psutil.process_iter(["pid", "name"]):
        if (p.info["name"] or "").lower() != name:
            continue
        try:
            proc = psutil.Process(p.info["pid"])
        except psutil.Error:
            continue
        try:
            if not proc.is_running():
                continue
            proc.nice(psutil.HIGH_PRIORITY_CLASS)
            hit += 1
        except psutil.AccessDenied:
            pass
        except psutil.NoSuchProcess:
            pass
        except Exception:
            pass
    return hit



GPU_BASIC = ("microsoft basic display", "microsoft remote display", "remote desktop",
             "standard vga", "virtual display", "citrix", "parsec")
GPU_LABEL_MAX = 34                     # OVERVIEW clips the adapter label to this


def _gpu_short(name):
    """Compact adapter name for the fixed-width OVERVIEW row.

    'NVIDIA GeForce RTX 4060 Laptop GPU' -> 'RTX 4060 Laptop', so two adapters can share
    the row instead of only one fitting. Only words that add nothing once the model number
    is there are dropped; a name it does not recognise comes back untouched.
    """
    s = name.strip()
    for junk in ("(R)", "(TM)", "(r)", "(tm)"):
        s = s.replace(junk, "")
    s = " ".join(s.split())
    for prefix in ("NVIDIA GeForce ", "NVIDIA ", "GeForce "):
        if s.lower().startswith(prefix.lower()):
            s = s[len(prefix):]
            break
    if s.lower().endswith(" gpu"):
        s = s[:-4]
    if s.lower().endswith(" graphics"):
        s = s[:-9]
    return s.strip() or name.strip()


def _probe(cmd, seconds):
    """One probe, hard-capped at `seconds`: its decoded stdout, or "" if it failed/slow.

    Output goes to a temp file rather than a pipe. subprocess.run's timeout kills only the
    direct child, so a grandchild still holding the pipe keeps the read blocked long past
    the timeout - the one case where a hung probe never returns. A file keeps the read
    local, and the child is killed when the wait expires, so this returns by `seconds`.
    """
    with tempfile.TemporaryFile() as out:
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.DEVNULL, creationflags=NOWIN)
        except OSError:
            return ""                     # wmic gone, or the launcher is blocked by policy
        try:
            p.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                p.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass                       # unkillable child: stop waiting, report nothing
            return ""
        if p.returncode != 0:
            return ""
        out.seek(0)
        return out.read().decode(locale.getpreferredencoding(False), "replace")


def gpu_names(timeout=1.5, budget=3.2):
    """Every graphics adapter name, or [] when nothing answers within `budget`.

    wmic is being removed from newer Windows builds, so it is tried first and PowerShell's
    CIM cmdlet is the fallback. The wmic probe is capped at 1.0s and the CIM probe at
    `timeout` (1.5s by default), each clamped to the remaining budget, so this always
    returns by `budget` plus the probe kill waits and the OVERVIEW page's DETECTING... clears
    fast even when both probes time out.
    """
    deadline = time.monotonic() + budget
    wmic_cap = 1.0
    commands = [
        ["wmic", "path", "win32_VideoController", "get", "name"],
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"],
    ]
    for i, cmd in enumerate(commands):
        left = deadline - time.monotonic()
        if left < 0.3:                  # no time left for another probe
            break
        cap = wmic_cap if i == 0 else timeout
        out = _probe(cmd, min(cap, left))
        names = []
        for line in out.splitlines():
            name = line.strip()
            # wmic prints a "Name" header; the remaining rows are the adapters
            if not name or name.lower() == "name" or name in names:
                continue
            names.append(name)
        if names:
            return names
    return []


def gpu_name():
    """OVERVIEW label: every real adapter when they fit, else the main one plus a count."""
    names = gpu_names()
    if not names:
        return "UNKNOWN"

    def is_basic(n):
        low = n.lower()
        return any(tag in low for tag in GPU_BASIC)

    # real adapters before basic/remote ones, otherwise Windows' own order. Nothing here
    # guesses which card is faster: a model number is not evidence of one ("Intel UHD 630"
    # is integrated, "TITAN Xp" is not), so no name pattern may promote an adapter.
    ordered = sorted(names, key=is_basic)
    real = [n for n in ordered if not is_basic(n)] or ordered[:1]
    short = []
    for n in real:
        s = _gpu_short(n)
        # two different names can compact to the same text ("AMD Radeon(TM) Graphics" and
        # "AMD Radeon Graphics"); showing it twice would read as one adapter listed twice
        if s.lower() not in {seen.lower() for seen in short}:
            short.append(s)
    collapsed = len(real) - len(short)
    joined = " + ".join(short)
    if not collapsed and len(joined) <= GPU_LABEL_MAX:
        return joined                  # a hybrid laptop fits both adapters on the row
    base = short[0]                    # too long, or two names compact to one: name + count
    extra = len(real) - 1
    suffix = f" +{extra}" if extra else ""
    room = GPU_LABEL_MAX - len(suffix)
    if len(base) > room:
        base = base[:room].rstrip(" (")
    return base + suffix


# ---- diagnostics
# A windowed onefile exe has no console, so an uncaught exception used to vanish with the
# window. Everything here stays on this machine: one rolling log file and a clipboard copy
# the user chooses to paste. Nothing is uploaded, and text is redacted before it is written
# or copied - no license key or email is logged in the first place, this is the second line.
LOG_FILE = os.path.join(CONFIG_DIR, LEGACY_LOG_NAME)   # legacy filename; support paths use it
LOG_MAX_BYTES = 128 * 1024
LOG_TAIL = 40                       # lines included in a copied report
_log_lock = threading.Lock()
_log_secrets = set()

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PROFILE_RE = re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/\r\n\"']+")


def remember_secret(*values):
    """Register a value (license key, email) that must never appear in a log or report."""
    for value in values:
        value = str(value or "").strip()
        if len(value) >= 4:
            _log_secrets.add(value)


def _replace_ci(text, needle, replacement):
    return re.sub(re.escape(needle), lambda _m: replacement, text, flags=re.IGNORECASE)


def redact(text):
    """Scrub registered secrets, email addresses and the user's own paths out of text."""
    text = str(text)
    for secret in list(_log_secrets):
        text = text.replace(secret, "[redacted]")
    text = EMAIL_RE.sub("<email>", text)
    # longest/most specific first: TEMP usually lives under LOCALAPPDATA, which lives under
    # USERPROFILE, and replacing the parent first would leave the rest of the path behind
    for var, tag in (("TEMP", "<temp>"), ("TMP", "<temp>"), ("LOCALAPPDATA", "<localappdata>"),
                     ("APPDATA", "<appdata>"), ("USERPROFILE", "<userprofile>")):
        value = os.environ.get(var)
        if value and len(value) > 3:
            # plain, forward-slash and repr-escaped forms: a path can reach a log line
            # through any of them, and a doubled backslash would dodge a plain replace
            for form in {value, value.replace("\\", "/"), value.replace("\\", "\\\\")}:
                text = _replace_ci(text, form, tag)
    # any C:\Users\<name> the environment did not cover; the name may contain spaces
    text = PROFILE_RE.sub(r"\1<user>", text)
    # a bare username is deliberately not replaced: accounts called "Plan", "Admin" or
    # "Game" would corrupt the action log, and every path that carries the name is gone
    return text


def _rotate_log():
    """Keep one previous log file, so the live one cannot grow without bound."""
    try:
        if os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass


def log_event(message):
    """Append one timestamped, redacted line to the local log. Never raises."""
    try:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {redact(message)}\n"
        with _log_lock:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            _rotate_log()
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass                    # a log that can break an action is worse than no log


def log_exception(kind, exc_type, exc, tb):
    log_event(f"{kind}: {''.join(traceback.format_exception(exc_type, exc, tb)).strip()}")


def install_crash_log():
    """Route uncaught main-thread and worker-thread exceptions into the local log."""
    def on_main(exc_type, exc, tb):
        log_exception("CRASH", exc_type, exc, tb)
        sys.__excepthook__(exc_type, exc, tb)      # source runs still get their traceback

    def on_thread(args):
        if args.exc_type is SystemExit:
            return
        log_exception(f"CRASH in {getattr(args.thread, 'name', 'thread')}",
                      args.exc_type, args.exc_value, args.exc_traceback)
        threading.__excepthook__(args)

    sys.excepthook = on_main
    threading.excepthook = on_thread


def _recent_log():
    """The newest log lines, older rotated file included, so an action survives rotation."""
    lines = []
    for path in (LOG_FILE + ".1", LOG_FILE):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines.extend(f.readlines())
        except OSError:
            continue
    return "".join(deque(lines, maxlen=LOG_TAIL)).strip()


def diagnostics_header(gpu=""):
    """The fixed app/platform header. Deliberately composed outside redact(): a user
    called "admin" must not turn ADMIN into <user>. Everything below it is redacted."""
    return "\n".join([
        f"{APP_NAME} {APP_VERSION}",
        f"Windows {platform.release()} {platform.version()} ({platform.machine()})",
        "Python " + platform.python_version()
        + (" FROZEN" if getattr(sys, "frozen", False) else " SOURCE"),
        f"ADMIN {'YES' if is_admin() else 'NO'}",
        f"GPU {gpu or 'UNKNOWN'}",
    ])


def diagnostics_recent_log():
    """CONFIG and the newest log lines, still raw: compose_diagnostics does the redaction."""
    return f"CONFIG {CONFIG_DIR}\n\nRECENT LOG\n{_recent_log() or '(no entries yet)'}"


def compose_diagnostics(header, recent_log):
    """Join the unredacted fixed header to the redacted body. The report's only redaction."""
    return header + "\n" + redact(recent_log)


def diagnostics_text(gpu=""):
    """Clipboard text for COPY DIAGNOSTICS: version, GPU, platform and recent actions."""
    return compose_diagnostics(diagnostics_header(gpu), diagnostics_recent_log())


# Windows stores per-app GPU choices by executable path: value name = full .exe path,
# data "GpuPreference=2;" for high performance or "1;" for power saving. Same setting as
# Settings > Display > Graphics, under HKCU so no admin, applied on the game's next launch.
GPUPREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
GPU_HIGH = "GpuPreference=2;"


def game_path(path):
    """One owner for the text a LAUNCH box holds: whitespace and wrapping quotes removed.

    Explorer's Copy as path wraps the path in quotes, and storing it verbatim used to break
    os.startfile() even though the GPU preference and AUTO both accepted it. This does not
    resolve or absolutise anything: a .lnk, a URL-style launcher and a bare relative name
    stay what they are for everything downstream to judge.
    """
    return (path or "").strip().strip('"').strip()


# Image names of the launchers STOPPABLE already knows. Windows applies a GPU preference to
# the process it names, so a launcher's .exe is a real file that passes every other check and
# still does nothing for the game it starts. Reusing that table keeps one list of launchers.
LAUNCHER_EXES = frozenset(
    key if key.endswith(".exe") else key + ".exe"
    for key, (_label, group, _default) in STOPPABLE.items() if group == "LAUNCHER")


def is_launcher_exe(path):
    """True when path names a launcher rather than a game."""
    return os.path.basename(game_path(path)).lower() in LAUNCHER_EXES


# ------------------------------------------------------------ game libraries
# Read-only local detection for Steam, Epic and GOG. All filesystem and registry
# access happens in a worker; the UI gets a plain list of {name, exe, source, process}.
_GAME_SKIP_DIRS = {
    "redist", "redistributable", "redistributables", "_commonredist", "directx",
    "vcredist", "support", "installer", "installers", "tools", "editor", "sdk",
    "crashreport", "crashreporter", "crashreports", "easyanticheat", "battleye",
    "engine", "plugins", "prerequisites", "prereq", "dotnet", "physx", "python",
    "node_modules", "steamworks", "cef", "webhelper",
}
_GAME_SKIP_EXE = (
    "unins", "setup", "install", "redist", "vcredist", "dxsetup", "dxwebsetup",
    "crash", "report", "helper", "updat", "launcher", "server", "dedicated",
    "editor", "benchmark", "config", "repair", "cleanup", "prereq", "dotnet",
    "oalinst", "physx", "python", "node.exe", "cef", "webhelper", "overlay",
    "easyanticheat", "eac_", "battleye", "be_service", "start_protected",
    "unitycrash", "unrealcef", "shader", "compile", "zsync", "touchup",
)


def _norm_key(path):
    return os.path.normcase(os.path.abspath(path))


def _vdf_unescape(text):
    return text.replace("\\\\", "\\")


def _vdf_value(pattern, text, default=""):
    m = re.search(pattern, text, re.I)
    return _vdf_unescape(m.group(1)) if m else default


def _iter_exes(root, max_depth=3, limit=400):
    """Bounded walk for game executables. Run only on a worker thread."""
    if not root or not os.path.isdir(root):
        return
    stack = [(os.path.abspath(root), 0)]
    seen = 0
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        entries.sort(key=lambda e: e.name.lower(), reverse=True)
        for e in entries:
            seen += 1
            if seen > limit:
                return
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < max_depth and e.name.lower() not in _GAME_SKIP_DIRS:
                        stack.append((e.path, depth + 1))
                elif e.is_file(follow_symlinks=False) and e.name.lower().endswith(".exe"):
                    yield e.path, depth
            except OSError:
                continue


def best_game_exe(install_dir, name=""):
    """Pick the most likely game .exe in an install folder, read-only and bounded."""
    name_words = re.findall(r"[a-z0-9]+", (name or "").lower())
    name_key = "".join(name_words)
    best, best_score = "", None
    for path, depth in _iter_exes(install_dir):
        base = os.path.basename(path)
        low = base.lower()
        if low in LAUNCHER_EXES or any(w in low for w in _GAME_SKIP_EXE):
            continue
        stem = low[:-4]
        stem_words = re.findall(r"[a-z0-9]+", stem)
        score = -depth * 10
        if name_key:
            compact = "".join(stem_words)
            if (stem == name_key or compact == name_key
                    or (len(compact) >= 3 and (compact in name_key or name_key in compact))):
                score += 100
            else:
                score += 30 * len(set(name_words) & set(stem_words))
        try:
            score += min(os.path.getsize(path), 2_000_000_000) / 100_000_000
        except OSError:
            pass
        key = (score, -len(path), path.lower())
        if best_score is None or key > best_score:
            best, best_score = path, key
    return best


def _steam_library_dirs(root):
    root = os.path.abspath(root)
    dirs = [root]
    vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
    try:
        with open(vdf, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return dirs
    found = []
    for m in re.finditer(r'"path"\s+"((?:[^"\\]|\\.)*)"', text, re.I):
        found.append(_vdf_unescape(m.group(1)))
    # older Steam clients stored numbered library paths without a path key
    for m in re.finditer(r'^\s*"\d+"\s+"([A-Za-z]:[\\/][^"]+)"\s*$', text, re.M):
        found.append(_vdf_unescape(m.group(1)))
    seen = {_norm_key(root)}
    for p in found:
        if not p:
            continue
        p = p if os.path.isabs(p) else os.path.join(root, p.replace("\\\\", "\\"))
        try:
            p = os.path.normpath(p)
        except (OSError, ValueError):
            continue
        key = _norm_key(p)
        if key not in seen:
            seen.add(key)
            dirs.append(p)
    return dirs


def default_steam_roots():
    """Steam library roots from the registry and the default install folders."""
    roots = []
    if winreg:
        for hive, sub, value in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    p = str(winreg.QueryValueEx(k, value)[0] or "").strip()
                if p:
                    roots.append(os.path.normpath(p))
            except (OSError, TypeError, ValueError):
                pass
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env)
        if base:
            roots.append(os.path.join(base, "Steam"))
    out, seen = [], set()
    for p in roots:
        key = _norm_key(p)
        if key not in seen and os.path.isdir(p):
            seen.add(key)
            out.append(p)
    return out


def scan_steam_games(steam_root=None):
    """Read appmanifest_*.acf files from Steam libraries; never modifies Steam data."""
    roots = default_steam_roots() if steam_root is None else [steam_root]
    games, done = [], set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for lib in _steam_library_dirs(root):
            apps = os.path.join(lib, "steamapps")
            for acf in sorted(glob.glob(os.path.join(apps, "appmanifest_*.acf"))):
                try:
                    with open(acf, "r", encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except OSError:
                    continue
                name = _vdf_value(r'"name"\s+"((?:[^"\\]|\\.)*)"', text).strip()
                installdir = _vdf_value(r'"installdir"\s+"((?:[^"\\]|\\.)*)"', text).strip()
                if not installdir:
                    continue
                install_dir = os.path.normpath(os.path.join(apps, "common", installdir))
                key = _norm_key(install_dir)
                if key in done or not os.path.isdir(install_dir):
                    continue
                done.add(key)
                exe = best_game_exe(install_dir, name)
                if exe:
                    games.append({"name": name or os.path.basename(install_dir),
                                  "exe": exe, "source": "STEAM"})
    return games


def scan_epic_games(manifest_dir=None):
    """Read Epic Games Launcher .item manifests. Read-only."""
    if manifest_dir is None:
        base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        manifest_dir = os.path.join(base, "Epic", "EpicGamesLauncher", "Data", "Manifests")
    games = []
    for path in sorted(glob.glob(os.path.join(manifest_dir, "*.item"))):
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                data = json.load(f)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        name = str(data.get("DisplayName") or "").strip()
        loc = str(data.get("InstallLocation") or "").strip()
        if not name or not loc or not os.path.isdir(loc):
            continue
        exe = ""
        launch = str(data.get("LaunchExecutable") or "").strip()
        if launch:
            cand = launch if os.path.isabs(launch) else os.path.join(loc, launch.replace("/", os.sep))
            try:
                cand = os.path.normpath(cand)
            except (OSError, ValueError):
                cand = ""
            if cand.lower().endswith(".exe") and os.path.isfile(cand):
                exe = cand
        if not exe:
            exe = best_game_exe(loc, name)
        if exe:
            games.append({"name": name, "exe": exe, "source": "EPIC"})
    return games


def _gog_registry_entries():
    """GOG's per-game local registry entries, tolerant of missing keys."""
    entries = []
    if not winreg:
        return entries
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for base in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
            try:
                root_key = winreg.OpenKey(hive, base)
            except OSError:
                continue
            with root_key:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root_key, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root_key, sub) as k:
                            def val(n):
                                try:
                                    return str(winreg.QueryValueEx(k, n)[0] or "")
                                except OSError:
                                    return ""
                            entries.append({"name": val("gameName"), "path": val("path"),
                                            "exe": val("exe"), "launch": val("launchCommand")})
                    except OSError:
                        continue
    return entries


def _command_exe(command):
    command = (command or "").strip()
    if not command:
        return ""
    m = re.match(r'^"([^"]+)"', command)
    if m:
        return m.group(1)
    return command.split()[0]


def scan_gog_games(entries=None):
    """Read GOG local install entries; entries can be passed in tests, else registry."""
    if entries is None:
        entries = _gog_registry_entries()
    games = []
    for item in entries or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        folder = str(item.get("path") or "").strip()
        raw_exe = str(item.get("exe") or "").strip()
        launch = str(item.get("launch") or item.get("launchCommand") or "").strip()
        exe = ""
        if raw_exe:
            cand = raw_exe if os.path.isabs(raw_exe) else (
                os.path.join(folder, raw_exe) if folder else raw_exe)
            try:
                cand = os.path.normpath(cand)
            except (OSError, ValueError):
                cand = ""
            if cand.lower().endswith(".exe") and os.path.isfile(cand):
                exe = cand
        if not exe and launch:
            cand = _command_exe(launch)
            if cand and not os.path.isabs(cand) and folder:
                cand = os.path.join(folder, cand)
            try:
                cand = os.path.normpath(cand)
            except (OSError, ValueError):
                cand = ""
            if cand.lower().endswith(".exe") and os.path.isfile(cand):
                exe = cand
        if not exe and folder and os.path.isdir(folder):
            exe = best_game_exe(folder, name)
        if not exe:
            continue
        if not name:
            name = os.path.splitext(os.path.basename(exe))[0]
        games.append({"name": name, "exe": exe, "source": "GOG"})
    return games


def scan_game_libraries(steam_roots=None, epic_manifests=None, gog_entries=None):
    """Offline read-only scan of local Steam, Epic and GOG libraries.

    Every source is isolated: a missing store or a bad manifest cannot hide the
    games found by the others. Returns sorted, de-duplicated game entries.
    """
    games = []
    try:
        if steam_roots is None:
            games.extend(scan_steam_games())
        else:
            roots = ([steam_roots] if isinstance(steam_roots, (str, bytes, os.PathLike))
                     else list(steam_roots or []))
            for root in roots:
                games.extend(scan_steam_games(root))
    except Exception:
        pass
    try:
        if epic_manifests is None:
            games.extend(scan_epic_games())
        else:
            dirs = ([epic_manifests] if isinstance(epic_manifests, (str, bytes, os.PathLike))
                    else list(epic_manifests or []))
            for d in dirs:
                games.extend(scan_epic_games(d))
    except Exception:
        pass
    try:
        games.extend(scan_gog_games(gog_entries))
    except Exception:
        pass
    out, seen = [], set()
    for g in games:
        exe = g.get("exe") or ""
        if not exe:
            continue
        try:
            key = _norm_key(exe)
        except (OSError, ValueError):
            key = os.path.normcase(exe)
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": str(g.get("name") or os.path.basename(exe)),
                    "exe": exe, "source": str(g.get("source") or ""),
                    "process": os.path.basename(exe)})
    out.sort(key=lambda g: (g["name"].lower(), g["exe"].lower()))
    return out


def gpu_pref_exe(path):
    """Absolute path of an existing .exe - launcher or not - or "".

    Reading and clearing an entry has to work for every path Windows may already hold one
    for, including a launcher written before the write-side guard existed, so this does not
    apply the launcher filter that gpu_pref_target does.
    """
    path = game_path(path)
    if not path.lower().endswith(".exe"):
        return ""
    try:
        path = os.path.abspath(path)
        return path if os.path.isfile(path) else ""
    except OSError:
        return ""


def gpu_pref_target(path):
    """Absolute path of an existing .exe Windows can key a GPU preference to, or "".

    A shortcut, a folder or a launcher would key the wrong program and then do nothing
    when the game starts, so anything that is not the game's own .exe is rejected here
    rather than written and silently ignored. Only the write side refuses a launcher:
    gpu_pref_exe still resolves one, so turning the setting off can clear it.
    """
    path = gpu_pref_exe(path)
    if not path or is_launcher_exe(path):
        return ""
    return path


def gpu_pref_resolve(path, on):
    """The exe a read or write may touch: ON refuses a launcher, OFF still resolves one.

    One owner for that direction rule, so a new caller cannot get it backwards: pointing
    the setting at a launcher is refused, but a value an earlier version wrote for one has
    to stay readable and clearable.
    """
    return gpu_pref_target(path) if on else gpu_pref_exe(path)


def gpu_pref_refusal(path):
    """Why this LAUNCH box cannot take the GPU preference, or "" when it can.

    One explanation for both places that can ask - the toggle and SAVE PROFILE - so the
    same mistake is not described two different ways.
    """
    if gpu_pref_target(path):
        return ""
    boxed = game_path(path)
    if is_launcher_exe(boxed):
        return (f"{os.path.basename(boxed)} is the launcher, not the game.\n\n"
                "Windows would give the setting to the launcher and the game would start "
                "without it. Pick the game's own .exe - for Steam that is usually\n"
                "steamapps\\common\\<game>\\<game>.exe")
    return ("Put the game's .exe in LAUNCH first.\n\nWindows keys the GPU preference by "
            "executable path, so a shortcut or a launcher would not apply to the game.")


def _gpu_prefs():
    """{normcase(path): (stored name, data)} for every app Windows already has a choice for."""
    out = {}
    if not winreg:
        return out
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GPUPREF_KEY) as k:
            i = 0
            while True:
                try:
                    name, data, _kind = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                out[os.path.normcase(str(name))] = (str(name), str(data))
    except OSError:
        pass                    # no key yet means nothing has been chosen on this PC
    return out


def gpu_pref_is_high(exe):
    """True when Windows is set to run this exe on the high-performance GPU.

    Reads the value for any existing .exe, a launcher included: the badge reports what
    Windows holds, and OFF has to be able to confirm that a launcher's value is gone.
    """
    target = gpu_pref_exe(exe)
    if not target:
        return False
    hit = _gpu_prefs().get(os.path.normcase(target))
    if not hit:
        return False
    for part in hit[1].split(";"):
        name, _sep, value = part.partition("=")
        if name.strip().lower() == "gpupreference":
            return value.strip() == "2"
    return False


def gpu_pref_set(exe, on):
    """Turn Windows' high-performance GPU choice for one exe on, or delete it.

    True only when reading the value back agrees with what was asked for, so a denied
    write is reported as a failure instead of as done. Windows' own spelling of the path
    is reused when it already has one, otherwise a differently-cased duplicate would show
    up as a second entry in Settings > Display > Graphics.
    """
    target = gpu_pref_resolve(exe, on)
    if not target or not winreg:
        return False
    stored = _gpu_prefs().get(os.path.normcase(target))
    name = stored[0] if stored else target
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GPUPREF_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, GPU_HIGH)
            elif stored:
                winreg.DeleteValue(k, name)
    except OSError:
        return False
    return gpu_pref_is_high(target) == bool(on)


PROCESS_QUERY_LIMITED = 0x1000
PROCESS_SET_QUOTA = 0x0100


class PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def working_set(psapi, handle):
    """Bytes resident in a process right now, or None when it cannot be read."""
    try:
        counters = PMC()
        counters.cb = ctypes.sizeof(counters)
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
    except Exception:
        pass
    return None


def trim_ram():
    """Ask the kernel to trim each process's working set, and measure what that released.

    Returns (processes trimmed, bytes released). The byte count is the sum of the
    per-process working-set reductions measured around EmptyWorkingSet. It used to be the
    change in system-wide available memory, which also moves on its own with everything
    else running on the machine - so it was never the amount this function trimmed.
    """
    trimmed, released = 0, 0
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    for p in psutil.process_iter(["pid"]):
        try:
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED | PROCESS_SET_QUOTA, False,
                                     p.info["pid"])
        except Exception:
            continue
        if not h:                       # not ours to touch, or already gone
            continue
        try:
            before = working_set(psapi, h)
            if not psapi.EmptyWorkingSet(h):
                continue
            after = working_set(psapi, h)
            trimmed += 1
            if before is not None and after is not None and before > after:
                released += before - after
        except Exception:
            continue
        finally:
            kernel32.CloseHandle(h)
    return trimmed, released


SKIP_DIRS = {"$recycle.bin", "system volume information", "windows.old"}


def scan_largest(root, limit=20, max_files=150000):
    files, seen = [], 0
    for dirpath, dirs, names in os.walk(root, onerror=lambda e: None):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
        for name in names:
            fp = os.path.join(dirpath, name)
            try:
                sz = os.path.getsize(fp)
            except OSError:
                continue
            files.append((fp, sz))
            seen += 1
        if seen >= max_files:
            break
    files.sort(key=lambda x: -x[1])
    return files[:limit]


# ---- network helpers
PING_TARGETS = [("CLOUDFLARE", "1.1.1.1", 443), ("GOOGLE", "8.8.8.8", 443),
                ("QUAD9", "9.9.9.9", 443), ("OPENDNS", "208.67.222.222", 443)]


def tcp_ping(host, port=443, count=5, timeout=1.5):
    times = []
    for _ in range(count):
        t = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
            times.append((time.perf_counter() - t) * 1000)
        except OSError:
            pass
        time.sleep(0.15)
    loss = 100 * (count - len(times)) / count
    if not times:
        return {"avg": None, "min": None, "max": None, "jitter": None, "loss": loss}
    jitter = sum(abs(a - b) for a, b in zip(times, times[1:])) / max(len(times) - 1, 1)
    return {"avg": sum(times) / len(times), "min": min(times), "max": max(times),
            "jitter": jitter, "loss": loss}


# ---- display tuning helpers
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
PW, PH = 640, 300
DISPLAY_DEFAULTS = {"hue": 0, "sat": 100, "vib": 100, "temp": 0, "red": 100, "green": 100,
                    "blue": 100, "bright": 0, "contrast": 100}
DISPLAY_PRESETS = {"Stock": {}, "Golden Hour": {"temp": 42, "sat": 118, "contrast": 106},
                   "Arctic Blue": {"temp": -48, "sat": 108, "hue": -5},
                   "Vivid Nature": {"sat": 150, "vib": 130, "contrast": 104},
                   "Moody Film": {"sat": 72, "contrast": 112, "temp": 8, "bright": -4}}
SLIDERS_COLOR = (("hue", "HUE", -180, 180), ("sat", "SATURATION", 0, 300), ("vib", "VIBRANCE", 0, 200),
                 ("temp", "TEMPERATURE", -100, 100), ("red", "RED", 0, 200), ("green", "GREEN", 0, 200),
                 ("blue", "BLUE", 0, 200))
SLIDERS_TONE = (("bright", "BRIGHTNESS", -50, 50), ("contrast", "CONTRAST", 50, 150))
IDENTITY = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0])


def fmt_dv(key, v):
    if key == "hue":
        return f"{v:+.0f}\u00b0"
    if key == "temp":
        return "NEUTRAL" if round(v) == 0 else f"{'WARM' if v > 0 else 'COOL'} {abs(v):.0f}"
    if key == "bright":
        return f"{v:+.0f}"
    return f"{v:.0f}%"


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def color_matrix(v):
    # column-vector convention: out = M * in + offset
    ang = math.radians(v["hue"])
    c, sn = math.cos(ang), math.sin(ang)
    hue = [[.213 + c * .787 - sn * .213, .715 - c * .715 - sn * .715, .072 - c * .072 + sn * .928],
           [.213 - c * .213 + sn * .143, .715 + c * .285 + sn * .140, .072 - c * .072 - sn * .283],
           [.213 - c * .213 - sn * .787, .715 - c * .715 + sn * .715, .072 + c * .928 + sn * .072]]
    sat = v["sat"] / 100 * (1 + 0.35 * (v["vib"] - 100) / 100)   # vibrance approximated as extra saturation
    lum = (0.2126, 0.7152, 0.0722)
    satm = [[(1 - sat) * lum[j] + (sat if i == j else 0) for j in range(3)] for i in range(3)]
    t = v["temp"] / 100 * 0.25
    temp = [[1 + t, 0, 0], [0, 1, 0], [0, 0, 1 - t]]
    gain = [[v["red"] / 100, 0, 0], [0, v["green"] / 100, 0], [0, 0, v["blue"] / 100]]
    k = v["contrast"] / 100
    con = [[k, 0, 0], [0, k, 0], [0, 0, k]]
    m = mat_mul(con, mat_mul(gain, mat_mul(temp, mat_mul(satm, hue))))
    off = (0.5 - 0.5 * k) + v["bright"] / 250
    return m, [off, off, off]


def process(im, m, off):
    mat = (m[0][0], m[0][1], m[0][2], off[0] * 255, m[1][0], m[1][1], m[1][2], off[1] * 255,
           m[2][0], m[2][1], m[2][2], off[2] * 255)
    return im.convert("RGB", mat)


def make_scene(w, h, seed=7):
    # last-resort fallback only: a drawn dawn landscape used when neither a user photo nor
    # the bundled SuperTuxKart preview asset can be loaded.
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    horizon = int(h * 0.60)

    top, mid, bot = (24, 32, 60), (198, 108, 102), (255, 190, 118)
    for y in range(horizon):
        t = y / horizon
        if t < 0.55:
            tt = t / 0.55
            c = tuple(int(top[i] + (mid[i] - top[i]) * tt) for i in range(3))
        else:
            tt = (t - 0.55) / 0.45
            c = tuple(int(mid[i] + (bot[i] - mid[i]) * tt) for i in range(3))
        d.line([(0, y), (w, y)], fill=c)

    sun_x, sun_y = int(w * 0.64), int(horizon * 0.68)
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for rad, col in ((w * .10, (255, 196, 130)), (w * .055, (255, 214, 156)),
                     (w * .024, (255, 240, 206))):
        gd.ellipse([sun_x - rad, sun_y - rad, sun_x + rad, sun_y + rad], fill=col)
    glow = glow.filter(ImageFilter.GaussianBlur(int(w * .03)))
    im = Image.blend(im, ImageChops.screen(im, glow), 0.8)
    ImageDraw.Draw(im).ellipse([sun_x - w * .028, sun_y - w * .028, sun_x + w * .028, sun_y + w * .028],
                               fill=(255, 250, 232))

    clouds = Image.new("L", (w, h), 0)
    cd = ImageDraw.Draw(clouds)
    for _ in range(16):
        cx, cy = rnd.uniform(0, w), rnd.uniform(0, horizon * 0.55)
        rw, rh = rnd.uniform(w * .08, w * .2), rnd.uniform(6, 16)
        cd.ellipse([cx - rw, cy - rh, cx + rw, cy + rh], fill=rnd.randint(40, 110))
    clouds = clouds.filter(ImageFilter.GaussianBlur(14))
    im = Image.composite(Image.new("RGB", (w, h), (255, 244, 234)), im,
                         clouds.point(lambda v: int(v * 0.45)))

    for layer, (base_y, amp, color, blur) in enumerate((
            (horizon - 10, h * .07, (150, 148, 176), 4),
            (horizon + 2, h * .11, (96, 92, 120), 2),
            (horizon + 14, h * .16, (54, 52, 68), 0))):
        steps = 10
        pts = [(0, horizon + 30)]
        for i in range(steps + 1):
            x = w * i / steps
            y = (base_y - amp * abs(math.sin(i * 1.35 + layer * 2.1))
                 - rnd.uniform(0, amp * 0.4))
            pts.append((x, y))
        pts.append((w, horizon + 30))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).polygon(pts, fill=255)
        band = Image.new("RGB", (w, h), color)
        if blur:
            mask = mask.filter(ImageFilter.GaussianBlur(blur))
        im.paste(band, (0, 0), mask)

    d = ImageDraw.Draw(im)
    wtop, wbot = (66, 66, 92), (26, 28, 42)
    for y in range(horizon, h):
        t = (y - horizon) / max(h - horizon, 1)
        d.line([(0, y), (w, y)], fill=tuple(int(wtop[i] + (wbot[i] - wtop[i]) * t) for i in range(3)))
    for i in range(8):
        y = horizon + 6 + i * (h - horizon) // 10
        if y >= h - 4:
            break
        wob = math.sin(i * 1.7) * (w * .02)
        half = w * .05 * (1 - i / 10)
        d.line([(sun_x - half + wob, y), (sun_x + half + wob, y)], fill=(222, 170, 142), width=2)

    fg_top = int(h * 0.93)
    d.rectangle([0, fg_top, w, h], fill=(16, 18, 22))
    for _ in range(int(w / 14)):
        x = rnd.uniform(0, w)
        hgt = rnd.uniform(h * .03, h * .07)
        d.line([(x, fg_top), (x + rnd.uniform(-4, 4), fg_top - hgt)], fill=(12, 14, 16), width=2)

    noise = Image.effect_noise((w, h), 16).convert("L")
    grain = Image.merge("RGB", (noise, noise, noise))
    im = Image.blend(im, grain, 0.035)
    vign = Image.new("L", (w, h), 0)
    ImageDraw.Draw(vign).ellipse([-w * .25, -h * .4, w * 1.25, h * 1.4], fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(int(w * .12)))
    im = Image.composite(im, Image.new("RGB", (w, h), (0, 0, 0)),
                         vign.point(lambda v: 255 - int((255 - v) * 0.45)))
    return im


BUNDLED_PREVIEW = os.path.join("assets", "preview.jpg")
PHOTO_CANDIDATES = ("preview.jpg", "preview.jpeg", "preview.png",
                    os.path.join("assets", "preview.jpg"), os.path.join("assets", "preview.jpeg"),
                    os.path.join("assets", "preview.png"))
PREVIEW_CREDIT = "SUPERTUXKART (CC BY 3.0)"
PREVIEW_AUTHOR = "STK dev team"
PREVIEW_SOURCE_URL = (
    "https://commons.wikimedia.org/wiki/File:Supertuxkart-0.9-screenshot-2.jpg")
PREVIEW_LICENSE_URL = "https://creativecommons.org/licenses/by/3.0/"


def preview_credit_text():
    return ("Preview image: SuperTuxKart in-game screenshot\n"
            f"Author: {PREVIEW_AUTHOR}\n"
            f"Source: {PREVIEW_SOURCE_URL}\n"
            "License: Creative Commons Attribution 3.0 Unported (CC BY 3.0)\n"
            f"{PREVIEW_LICENSE_URL}\n"
            "Changes: center-cropped and resized for the preview; color grading is applied live.\n\n"
            f"To use your own photo, drop preview.jpg (or .jpeg / .png) next to {APP_NAME} "
            "or in an assets folder beside it.")


def app_dir():
    try:
        base = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
        return os.path.dirname(base)
    except Exception:
        return os.getcwd()


def _preview_from(path, w, h):
    try:
        with Image.open(path) as src:
            im = src.convert("RGB")
        sw, sh = im.size
        target, ratio = w / h, sw / sh
        if ratio > target:
            nw = int(sh * target)
            x0 = (sw - nw) // 2
            im = im.crop((x0, 0, x0 + nw, sh))
        else:
            nh = int(sw / target)
            y0 = (sh - nh) // 2
            im = im.crop((0, y0, sw, y0 + nh))
        return im.resize((w, h), Image.LANCZOS)
    except Exception:
        return None


def load_base_scene(w, h):
    """Return (image, source) for the DISPLAY preview.

    source is "user" for a preview.jpg/.jpeg/.png beside the app (or in an assets folder
    beside it), "bundled" for the shipped SuperTuxKart screenshot (CC BY 3.0, see
    assets/CREDITS.md), or "generated" for the drawn fallback if neither can be loaded.
    """
    bundled = resource_path(BUNDLED_PREVIEW)
    bundled_key = os.path.normcase(os.path.abspath(bundled))
    for name in PHOTO_CANDIDATES:
        path = os.path.join(app_dir(), name)
        if not os.path.isfile(path):
            continue
        if os.path.normcase(os.path.abspath(path)) == bundled_key:
            continue  # the shipped asset itself when running from a source checkout
        im = _preview_from(path, w, h)
        if im is not None:
            return im, "user"
    if os.path.isfile(bundled):
        im = _preview_from(bundled, w, h)
        if im is not None:
            return im, "bundled"
    return make_scene(w, h), "generated"


def load_settings():
    """Saved settings, the last good settings.json.bak, else {}."""
    return _load_json(SETTINGS_FILE, dict, {})


def save_settings(data):
    """Write settings.json atomically, keeping the previous good contents as .bak."""
    _write_json(SETTINGS_FILE, data, dict)


# ------------------------------------------------------------ licensing
# Gumroad handles key generation and refunds/chargebacks for you, so there is no server
# of your own to run. Fill product_id (or product_permalink) in before you sell a build;
# while both are blank the app runs as an unrestricted developer build.
LICENSE_CONFIG = {
    "product_id": "",          # <- Gumroad product id (the long id from the product's URL)
    "product_permalink": "",   # <- legacy fallback; products made after Jan 2023 need product_id
    "store_url": "",           # <- your Gumroad page, opened by BUY A LICENSE
    "trial_days": 14,
    "recheck_days": 7,         # re-verify with the server this often (offline keeps working)
    "dev_tools": False,        # true = always show DEV TOOLS. MUST be false in builds you sell.
}
# The signature key is embedded in every build, so it is not a secret from someone who
# unpacks the exe: it stops a hand edit, not a determined patcher. The record is deliberately
# not bound to a machine, so copying license.json between PCs keeps working; seat limits are
# a separate product decision. Rotating the key or bumping the record version invalidates
# every signed record; do either only with a migration plan.
LICENSE_SIG_KEY = b"sf-license-v1-4f1c9a7e2b8d6350"
LICENSE_RECORD_VERSION = 1
LEGACY_LICENSE_DAYS = 30       # an unsigned record from an older build verifies within this
LEGACY_LICENSE_UNTIL = 1814313600   # 2027-06-30 UTC: no unsigned record works after this
LICENSE_CLOCK_SKEW = 300       # a timestamp this far ahead is a clock problem, not a license
PREMIUM_PAGES = {"GAME MODE", "PROFILES", "DISPLAY", "DISK", "BACKGROUND"}
LICENSE_FILE = os.path.join(CONFIG_DIR, "license.json")
DEV_FILE = os.path.join(CONFIG_DIR, "dev.json")
GUMROAD_VERIFY = "https://api.gumroad.com/v2/licenses/verify"
GUMROAD_SALES = "https://api.gumroad.com/v2/sales"


def _epoch(value):
    """A plausible unix timestamp, or None for junk in a hand-edited file or registry value."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 1000000000 else None      # anything before 2001 is junk


def read_trial_anchor():
    """(start, seen) epoch seconds from HKCU, or (None, None) when nothing is stored."""
    if winreg is None:
        return None, None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_KEY) as k:
            return (int(winreg.QueryValueEx(k, "start")[0]),
                    int(winreg.QueryValueEx(k, "seen")[0]))
    except (OSError, ValueError):
        return None, None


def write_trial_anchor(start, seen):
    if winreg is None:
        return
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APP_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "start", 0, winreg.REG_DWORD, int(start))
            winreg.SetValueEx(k, "seen", 0, winreg.REG_DWORD, int(seen))
    except (OSError, ValueError):
        pass            # a locked-down machine keeps settings.json as its only anchor


def trial_anchor(settings):
    """Earliest install date we can prove, and the latest date this PC has ever seen.

    Both anchors are consulted so deleting settings.json cannot restart the trial, and the
    newest timestamp is remembered so winding the clock back cannot add days. Clearing the
    settings file *and* HKCU\\Software\\SpaceFlex still starts a fresh trial - there is no
    server to ask, so that is the floor.
    """
    now = int(time.time())
    reg_start, reg_seen = read_trial_anchor()
    starts = [v for v in (_epoch(reg_start), _epoch(settings.get("first_run"))) if v]
    start = min(starts) if starts else now
    seen = max(now, start)
    # a "latest seen" more than 400 days ahead is corrupt, not a rollback worth honouring
    seen_reg = _epoch(reg_seen)
    if seen_reg and start <= seen_reg <= now + 400 * 86400:
        seen = max(seen, seen_reg)
    if settings.get("first_run") != start:
        settings["first_run"] = start
        try:
            save_settings(settings)
        except OSError:
            pass
    if (reg_start, reg_seen) != (start, seen):
        write_trial_anchor(start, seen)
    return start, seen


# ------------------------------------------------------------ updates
# Point ONE of these at where you publish builds, then the app updates itself from then on.
# github_repo is easiest: create a repo, push, tag a release, and GitHub hosts the exe for you.
UPDATE_CONFIG = {
    "github_repo": "reidbiddy/spaceflex",   # newest GitHub release is the update source
    "feed_url": "",            # or a JSON: {"version", "url", "sha256", "notes"}
    "check_on_start": True,
}


def devtools_enabled():
    # --dev is a developer-build switch, not a way into a sellable build. A build with a
    # product config ignores the flag; otherwise `SpaceFlex.exe --dev` opens DEV TOOLS and
    # TEST- keys unlock premium in a licensed build.
    if license_enabled():
        return bool(LICENSE_CONFIG.get("dev_tools"))
    return bool(LICENSE_CONFIG.get("dev_tools")) or "--dev" in sys.argv


def load_dev():
    try:
        with open(DEV_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_dev(data):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:
        with open(DEV_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass


def license_enabled():
    return bool(LICENSE_CONFIG["product_id"] or LICENSE_CONFIG["product_permalink"])


def resource_path(name):
    # works both from source (file beside spaceflex.py) and inside a PyInstaller bundle (_MEIPASS)
    base = getattr(sys, "_MEIPASS", "") or os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(base, name), os.path.join(app_dir(), name)):
        if os.path.isfile(p):
            return p
    return os.path.join(base, name)


def _license_payload(data):
    """The signed fields, normalized. Anything else in the file is not covered."""
    try:
        stamp = int(float(data.get("validated_at") or 0))
    except (TypeError, ValueError, OverflowError):
        stamp = 0
    try:
        version = int(data.get("v") or LICENSE_RECORD_VERSION)
    except (TypeError, ValueError, OverflowError):
        version = LICENSE_RECORD_VERSION
    return {"v": version,
            "key": str(data.get("key") or ""),
            "email": str(data.get("email") or ""),
            "valid": bool(data.get("valid")),
            "validated_at": stamp}


def _license_sig(data):
    """HMAC-SHA256 over the canonical signed fields."""
    blob = json.dumps(_license_payload(data), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hmac.new(LICENSE_SIG_KEY, blob, hashlib.sha256).hexdigest()


def load_license():
    """Read and validate license.json. A hand-edited file must never raise or unlock.

    Returns the record plus two in-memory flags: `_signed` (the signature matched) and
    `_legacy` (the file has no signature, so an older build wrote it). A signature that does
    not match is not a record at all and is dropped. A non-numeric, ancient or future
    `validated_at` is zeroed and `valid` is forced False so the normal recheck runs; that
    closes the negative-age skip whether or not the record is signed.
    """
    raw = _load_json(LICENSE_FILE, dict, {})
    if not isinstance(raw, dict) or not raw:
        return {}
    data = dict(raw)
    data["key"] = data.get("key") if isinstance(data.get("key"), str) else ""
    data["email"] = data.get("email") if isinstance(data.get("email"), str) else ""
    data["valid"] = data.get("valid") if isinstance(data.get("valid"), bool) else False
    stamp = data.get("validated_at")
    try:
        stamp_ok = (isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
                    and math.isfinite(float(stamp)) and stamp > 0)
    except (TypeError, ValueError, OverflowError):
        stamp_ok = False
    data["validated_at"] = int(stamp) if stamp_ok else 0
    has_sig = "sig" in data
    sig = data.pop("sig", None)
    signed = False
    if has_sig and isinstance(sig, str):
        try:
            signed = hmac.compare_digest(sig.encode("utf-8"),
                                         _license_sig(data).encode("ascii"))
        except (UnicodeError, TypeError):
            signed = False
    if has_sig and not signed:
        return {}           # tampered: a present signature must be a matching string
    now = int(time.time())
    if (not stamp_ok or data["validated_at"] < 1000000000
            or data["validated_at"] > now + LICENSE_CLOCK_SKEW):
        data["validated_at"] = 0
        data["valid"] = False
    data["_signed"] = signed
    data["_legacy"] = not has_sig
    return data


def save_license(data):
    """Sign and replace license.json atomically, keeping the previous good file as .bak.

    The key is embedded in the build, so this stops a hand edit, not someone who unpacks the
    exe. It is worth it because the previous shape - any JSON with `valid: true` - cost an
    attacker seconds. The signature is stripped from private flags, so callers may pass the
    loaded record back with `_signed`/`_legacy` still on it.
    """
    payload = _license_payload(data)
    payload["sig"] = _license_sig(payload)
    previous_key = ""
    try:
        with open(LICENSE_FILE, encoding="utf-8") as f:
            previous_key = str((json.load(f) or {}).get("key") or "")
    except Exception:
        previous_key = ""
    try:
        _write_json(LICENSE_FILE, payload, dict)
    except (OSError, RecursionError):
        return
    if not payload["key"] or previous_key != payload["key"]:
        # a key change (or an unreadable previous record) must not leave an old key
        # recoverable from the backup
        try:
            os.remove(LICENSE_FILE + ".bak")
        except OSError:
            pass


def _mark_license_signed(data):
    """The file on disk was just written signed; keep the loaded record in step."""
    data["_signed"], data["_legacy"] = True, False


def clear_license():
    """Delete license.json and every sibling copy, so a removed key cannot come back."""
    for suffix in ("", ".bak", ".tmp", ".bad"):
        try:
            os.remove(LICENSE_FILE + suffix)
        except OSError:
            pass


def license_trusted(data, now=None):
    """Whether a loaded record may grant premium right now.

    A signed record is trusted until the normal recheck says otherwise. An unsigned record
    from an older build is trusted for LEGACY_LICENSE_DAYS after its last validation, and
    never after LEGACY_LICENSE_UNTIL, while check_license() tries to replace it signed.
    Callers pass max(time.time(), trial_seen) so a wound-back clock cannot revive the window.
    """
    if not isinstance(data, dict) or not data.get("valid"):
        return False
    if data.get("_signed"):
        return True
    if not data.get("_legacy"):
        return False
    now = time.time() if now is None else now
    if now > LEGACY_LICENSE_UNTIL:
        return False
    stamp = data.get("validated_at") or 0
    return 0 < stamp and (now - stamp) <= LEGACY_LICENSE_DAYS * 86400


def verify_license(key):
    """Ask Gumroad about a key.

    Returns (True, msg, email) for a live license, (False, msg, "") for a key that is
    invalid/refunded/charged back, or (None, msg, "") when the server could not be reached.
    The None case is kept separate on purpose: a network blip must never wipe a paid license.
    """
    payload = {"license_key": key.strip(), "increment_uses_count": "false"}
    if devtools_enabled() and key.strip().upper().startswith("TEST-"):
        return True, "TEST KEY ACCEPTED (DEV MODE ONLY)", "dev@local"
    if LICENSE_CONFIG["product_id"]:
        payload["product_id"] = LICENSE_CONFIG["product_id"]
    else:
        payload["product_permalink"] = LICENSE_CONFIG["product_permalink"]
    body = None
    try:
        req = urllib.request.Request(
            GUMROAD_VERIFY, data=urllib.parse.urlencode(payload).encode(),
            headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}",
                     "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()          # Gumroad answers 404 for a bad key - still parse it
        body = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None, "COULD NOT REACH THE LICENSE SERVER - CHECK YOUR CONNECTION", ""

    if not isinstance(body, dict) or not body.get("success"):
        return False, "KEY NOT RECOGNISED - CHECK IT AND TRY AGAIN", ""
    purchase = body.get("purchase") or {}
    if purchase.get("refunded"):
        return False, "THIS PURCHASE WAS REFUNDED", ""
    if purchase.get("chargebacked"):
        return False, "THIS PURCHASE WAS CHARGED BACK", ""
    if purchase.get("subscription_ended_at"):
        return False, "THIS SUBSCRIPTION HAS ENDED", ""
    return True, "LICENSE ACTIVATED", (purchase.get("email") or "")


def gumroad_sales(token, product_id="", max_pages=6):
    """List sales (and therefore license keys) for a product, newest first.

    Needs a Gumroad access token with the view_sales scope. Returns (sales, error);
    sales is None when the request failed.
    """
    out, page_key = [], None
    for _ in range(max_pages):
        params = {"access_token": token}
        if product_id:
            params["product_id"] = product_id
        if page_key:
            params["page_key"] = page_key
        try:
            with urllib.request.urlopen(
                    f"{GUMROAD_SALES}?{urllib.parse.urlencode(params)}", timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception:
            return None, "COULD NOT REACH GUMROAD - CHECK THE TOKEN AND YOUR CONNECTION"
        if not isinstance(body, dict) or not body.get("success"):
            return None, (body or {}).get("message") or "GUMROAD REJECTED THE TOKEN"
        out.extend(body.get("sales") or [])
        page_key = body.get("next_page_key")
        if not page_key:
            break
    out.sort(key=lambda s: str(s.get("created_at") or ""), reverse=True)
    return out, ""


def version_tuple(v):
    parts = []
    for piece in str(v).lstrip("vV").split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits or 0))
    return tuple(parts)


def fetch_update():
    """Return (info, "") for the newest published build, or (None, reason)."""
    repo = UPDATE_CONFIG["github_repo"].strip()
    feed = UPDATE_CONFIG["feed_url"].strip()
    try:
        if repo:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/releases/latest",
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if not isinstance(data, dict):
                return None, "UNEXPECTED RESPONSE FROM GITHUB"
            assets = data.get("assets") or []
            exe = next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)
            if not exe:
                return None, "THE LATEST RELEASE HAS NO .EXE ATTACHED"
            digest = str(exe.get("digest") or "")
            sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
            return {"version": str(data.get("tag_name") or "").lstrip("vV"),
                    "url": str(exe.get("browser_download_url") or ""),
                    "sha256": sha, "notes": str(data.get("body") or "")}, ""
        if feed:
            req = urllib.request.Request(feed, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if not isinstance(data, dict) or not data.get("version") or not data.get("url"):
                return None, "UPDATE FEED NEEDS version AND url"
            return {"version": str(data["version"]).lstrip("vV"), "url": str(data["url"]),
                    "sha256": str(data.get("sha256") or ""),
                    "notes": str(data.get("notes") or "")}, ""
    except Exception:
        return None, "COULD NOT CHECK FOR UPDATES - CHECK YOUR CONNECTION"
    return None, "NO UPDATE SOURCE CONFIGURED"


def download_file(url, dest, progress=None, expected_sha=""):
    """Stream a build to disk, verifying size and (if given) SHA-256."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, h = 0, hashlib.sha256()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if done < 500_000:
            os.remove(dest)
            return False, "THE DOWNLOADED FILE LOOKS TOO SMALL - ABORTED"
        if expected_sha and h.hexdigest().lower() != expected_sha.lower():
            os.remove(dest)
            return False, "CHECKSUM MISMATCH - DOWNLOAD ABORTED"
        return True, ""
    except Exception:
        try:
            os.remove(dest)
        except OSError:
            pass
        return False, "DOWNLOAD FAILED - CHECK YOUR CONNECTION"


def autostart_command():
    """The command stored in HKCU Run: the app starts hidden, ready for the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}" --minimized'


def autostart_enabled():
    """True when the legacy Run value exists. Safe off the Tk thread."""
    if not winreg:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, LEGACY_NAME)
        return True
    except (OSError, AttributeError):
        return False


def write_autostart(on):
    if not winreg:
        return False
    # legacy value name: entries written by earlier builds are called SpaceFlex, and
    # renaming the value here would leave that entry behind and add a duplicate
    value = LEGACY_NAME
    cmd = autostart_command()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, value, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, value)
                except OSError:
                    pass
        if on:
            # a legacy entry disabled in Task Manager or the STARTUP page would stay
            # disabled even after its Run value is written again
            try:
                set_startup("HKEY_CURRENT_USER", value, True)
            except (OSError, AttributeError, KeyError, TypeError):
                pass
        return True
    except OSError:
        return False


_TRAY_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM)


class _TrayNotifyIconData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class _TrayWindowClass(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", _TRAY_WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HANDLE), ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
    ]


class TrayIcon:
    """Small Windows notification-area icon via Shell_NotifyIconW.

    The hidden message window lives on the Tk thread, so Tk's own message pump
    dispatches its messages. The window procedure only puts an action on a thread-safe
    queue; the Tk loop drains it with a timer, so no Tk call ever runs inside WNDPROC.
    """
    WM_TRAY = 0x8000 + 1
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    NIM_ADD, NIM_DELETE = 0, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
    MF_STRING, MF_SEPARATOR = 0, 0x800
    TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 2, 0x100, 0x80
    IDI_APPLICATION = 32512
    WNDPROC = _TRAY_WNDPROC
    WNDCLASSW = _TrayWindowClass
    NOTIFYICONDATAW = _TrayNotifyIconData

    def __init__(self, tooltip, on_open, on_undo, on_quit):
        if os.name != "nt":
            raise RuntimeError("tray needs Windows")
        self.tooltip = tooltip
        self._on_open, self._on_undo, self._on_quit = on_open, on_undo, on_quit
        self._actions = queue.SimpleQueue()
        self.ok = False
        self._hwnd = self._hicon = self._hinst = None
        self._class = f"FettleTray_{os.getpid()}_{id(self)}"
        self._icon_added = False
        self._wndproc_ref = None
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HANDLE
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.RegisterClassW.argtypes = [ctypes.POINTER(_TrayWindowClass)]
        u.RegisterClassW.restype = wintypes.WORD
        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE]
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                      wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.LoadImageW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadIconW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        u.LoadIconW.restype = wintypes.HANDLE
        u.DestroyIcon.argtypes = [wintypes.HANDLE]
        shell = ctypes.windll.shell32
        shell.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                            ctypes.POINTER(_TrayNotifyIconData)]
        shell.Shell_NotifyIconW.restype = wintypes.BOOL
        self._shell = shell
        u.CreatePopupMenu.restype = wintypes.HANDLE
        u.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t,
                                  wintypes.LPCWSTR]
        u.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                     wintypes.LPVOID]
        u.TrackPopupMenu.restype = wintypes.UINT
        u.DestroyMenu.argtypes = [wintypes.HANDLE]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                   wintypes.LPARAM]
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT
        self._u = u
        self._taskbar_msg = u.RegisterWindowMessageW("TaskbarCreated")
        self._wndproc_ref = _TRAY_WNDPROC(self._wndproc)
        hinst = k.GetModuleHandleW(None)
        self._hinst = hinst
        wc = _TrayWindowClass()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class
        if not u.RegisterClassW(ctypes.byref(wc)):
            raise RuntimeError("could not register tray window class")
        hwnd = u.CreateWindowExW(0, self._class, APP_NAME, 0, 0, 0, 0, 0,
                                 None, None, hinst, None)
        if not hwnd:
            u.UnregisterClassW(self._class, hinst)
            raise RuntimeError("could not create tray window")
        self._hwnd = hwnd
        self._hicon = u.LoadImageW(None, resource_path("spaceflex.ico"), self.IMAGE_ICON,
                                   0, 0, self.LR_LOADFROMFILE)
        if not self._hicon:
            self._hicon = u.LoadIconW(None, ctypes.c_void_p(self.IDI_APPLICATION))
        if not self._add_icon():
            self.stop()
            raise RuntimeError("could not add tray icon")
        self.ok = True

    def _wndproc(self, hwnd, msg, wparam, lparam):
        u = self._u
        try:
            if msg == self._taskbar_msg:
                self._icon_added = False
                self._add_icon()
                return 0
            if msg == self.WM_TRAY:
                event = lparam & 0xFFFF
                if event == self.WM_LBUTTONDBLCLK:
                    self._actions.put("open")
                elif event in (self.WM_RBUTTONUP, self.WM_CONTEXTMENU):
                    self._actions.put("menu")
                return 0
            if msg == self.WM_CLOSE:
                return 0
            if msg == self.WM_DESTROY:
                self._remove_icon()
                return 0
        except Exception:
            log_event("tray message failed")
            return 0
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _nid(self):
        nid = self.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(self.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = (self.tooltip or APP_NAME)[:127]
        return nid

    def _add_icon(self):
        if self._icon_added or not self._hwnd:
            return False
        nid = self._nid()
        self._icon_added = bool(self._shell.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid)))
        return self._icon_added

    def _remove_icon(self):
        if not self._icon_added or not self._hwnd:
            return
        nid = self._nid()
        self._shell.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(nid))
        self._icon_added = False

    def drain_actions(self):
        """Run queued tray actions on the Tk thread. Never call this from WNDPROC."""
        while True:
            try:
                action = self._actions.get_nowait()
            except queue.Empty:
                break
            try:
                if action == "open":
                    if self._on_open:
                        self._on_open()
                elif action == "menu":
                    self._show_menu()
                elif action == "undo":
                    if self._on_undo:
                        self._on_undo()
                elif action == "quit":
                    if self._on_quit:
                        self._on_quit()
            except Exception:
                log_event("tray callback failed")

    def _show_menu(self):
        hwnd = self._hwnd
        if not hwnd:
            return
        u = self._u
        cmd = 0
        menu = u.CreatePopupMenu()
        try:
            u.AppendMenuW(menu, self.MF_STRING, 1, "Open")
            u.AppendMenuW(menu, self.MF_STRING, 2, "Undo last boost")
            u.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
            u.AppendMenuW(menu, self.MF_STRING, 3, "Quit")
            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(hwnd)
            cmd = u.TrackPopupMenu(menu, self.TPM_RETURNCMD | self.TPM_RIGHTBUTTON |
                                   self.TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None)
            u.PostMessageW(hwnd, 0, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if cmd == 1 and self._on_open:
            self._on_open()
        elif cmd == 2 and self._on_undo:
            self._on_undo()
        elif cmd == 3 and self._on_quit:
            self._on_quit()

    def stop(self):
        self.ok = False
        hwnd = self._hwnd
        if not hwnd:
            return
        try:
            self._remove_icon()
            if self._u.DestroyWindow(hwnd):
                self._hwnd = None
                if self._hicon:
                    self._u.DestroyIcon(self._hicon)
                    self._hicon = None
            self._u.UnregisterClassW(self._class, self._hinst)
        except Exception:
            pass
        self._hwnd = None


class MAGCOLOREFFECT(ctypes.Structure):
    _fields_ = [("transform", (ctypes.c_float * 5) * 5)]


class ColorEffect:
    # Applies a color matrix to the whole screen via the Windows Magnification API.
    # This API has a few hard limits that no amount of retrying gets around: it has
    # no effect over a Remote Desktop session, inside most virtual machines, or while
    # the session is locked. Everywhere else it should work without admin rights.
    def __init__(self):
        self.ok = False
        self.mag = None
        try:
            mag = ctypes.windll.Magnification
            mag.MagInitialize.restype = ctypes.c_int
            mag.MagUninitialize.restype = ctypes.c_int
            mag.MagSetFullscreenColorEffect.restype = ctypes.c_int
            mag.MagSetFullscreenColorEffect.argtypes = [ctypes.POINTER(MAGCOLOREFFECT)]
            self.mag = mag
        except Exception:
            self.mag = None

    def _ensure_init(self):
        # lazy + repeatable on purpose: the first attempt can land before the window is
        # fully composited by DWM, and conditions like a locked session are temporary,
        # so every call gets a fresh try instead of giving up after the first failure
        if self.ok or not self.mag:
            return self.ok
        try:
            self.ok = bool(self.mag.MagInitialize())
        except Exception:
            self.ok = False
        return self.ok

    def retry(self):
        self.ok = False
        return self._ensure_init()

    def set(self, m, off):
        if not self._ensure_init():
            return False
        t = [[m[0][i], m[1][i], m[2][i], 0, 0] for i in range(3)]
        t += [[0, 0, 0, 1, 0], [off[0], off[1], off[2], 0, 1]]
        e = MAGCOLOREFFECT()
        for i in range(5):
            for j in range(5):
                e.transform[i][j] = t[i][j]
        try:
            ok = bool(self.mag.MagSetFullscreenColorEffect(ctypes.byref(e)))
        except Exception:
            ok = False
        if not ok:
            self.ok = False   # something broke the session (e.g. a lock) - re-init next time
        return ok

    def shutdown(self):
        if self.ok:
            self.set(*IDENTITY)
            try:
                self.mag.MagUninitialize()
            except Exception:
                pass


# ------------------------------------------------------------ custom widgets
def draw_brand_mark(canvas, size, bg):
    """The Fettle mark: a bold ember F drawn with rounded stroke ends."""
    canvas.delete("all")
    canvas.configure(bg=bg)
    width = max(2, round(size * 0.145))
    x0, x1 = size * 0.30, size * 0.73
    y0, y1 = size * 0.20, size * 0.80
    ym = y0 + (y1 - y0) * 0.45
    kw = dict(fill=ACCENT, width=width, capstyle=tk.ROUND, joinstyle=tk.ROUND)
    canvas.create_line(x0, y0, x0, y1, **kw)
    canvas.create_line(x0, y0, x1, y0, **kw)
    canvas.create_line(x0, ym, x0 + (x1 - x0) * 0.64, ym, **kw)


class SegBar(tk.Canvas):
    """Slim segmented gauge."""
    def __init__(self, master, segs=28, **kw):
        kw.setdefault("height", 8)
        kw.setdefault("width", 1)
        super().__init__(master, bg=PANEL, highlightthickness=0, **kw)
        self.segs, self.pct = segs, 0
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, pct):
        self.pct = pct
        self.draw()

    def draw(self):
        self.delete("all")
        w, h, gap = self.winfo_width(), self.winfo_height(), 3
        if w < 8 or h < 2:
            return
        sw = max(1.5, (w - gap * (self.segs - 1)) / self.segs)
        lit = round(self.segs * self.pct / 100)
        col = ALERT if self.pct >= 85 else ACCENT
        for i in range(self.segs):
            x = i * (sw + gap)
            if x + sw > w:
                break
            self.create_line(x, h / 2, x + sw, h / 2, width=max(2, h - 2),
                             capstyle=tk.ROUND, fill=col if i < lit else TRACK)


class Graph(tk.Canvas):
    """Rolling CPU / memory history, with a faint area fill under each line."""
    def __init__(self, master, **kw):
        kw.setdefault("height", 150)
        kw.setdefault("width", 1)
        super().__init__(master, bg=PANEL, highlightthickness=0, **kw)
        self.series = {"CPU": (ACCENT, CPU_FILL, deque(maxlen=60)),
                       "MEM": (LINE2, MEM_FILL, deque(maxlen=60))}
        self.bind("<Configure>", lambda e: self.draw())

    def push(self, cpu, mem):
        self.series["CPU"][2].append(cpu)
        self.series["MEM"][2].append(mem)
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            return
        left, right = 6, w - 6
        pad = min(8, h / 4)                    # keeps the live-dot ring inside the canvas
        traces = []
        for _key, (col, fill, d) in self.series.items():
            n = len(d)
            if not n:
                continue                       # no samples yet: draw no line at all
            step = (right - left) / max(d.maxlen - 1, 1)
            start = d.maxlen - n              # newest sample sits at the right edge
            pts = []
            for i, v in enumerate(d):
                v = max(0, min(100, v))
                pts += [left + (start + i) * step, h - pad - (h - 2 * pad) * v / 100]
            traces.append((col, pts))
            if n > 1:
                self.create_polygon(pts + [right, h, pts[0], h], fill=fill, outline="")
        # both fills land first, then every line: an opaque memory area must never
        # hide the CPU trace when memory is the higher series
        for q in (25, 50, 75):
            y = h - h * q / 100
            self.create_line(left, y, right, y, fill=EMPTY)
        for col, pts in traces:
            if len(pts) >= 4:                 # a single sample is a dot, not a line
                self.create_line(*pts, fill=col, width=2, smooth=False)
            # a live dot marks the newest sample at the right edge
            x, y = pts[-2], pts[-1]
            self.create_oval(x - 5, y - 5, x + 5, y + 5, outline=col, width=1)
            self.create_oval(x - 2, y - 2, x + 2, y + 2, fill=col, outline="")
        if len(self.series["CPU"][2]) < 10:
            self.create_text((left + right) / 2, h / 2, text="COLLECTING TELEMETRY...",
                             fill=MUTED, font=("Segoe UI", 8, "bold"))


class Meter(tk.Canvas):
    """A 3px progress line for dense list rows."""
    def __init__(self, master, **kw):
        kw.setdefault("height", 3)
        kw.setdefault("width", 1)
        super().__init__(master, bg=PANEL, highlightthickness=0, **kw)
        self.pct = 0
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, pct):
        self.pct = pct
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2:
            return
        self.create_rectangle(0, 0, w, h, fill=TRACK, outline="")
        self.create_rectangle(0, 0, max(0, w * min(self.pct, 100) / 100), h,
                              fill=ACCENT, outline="")


class Toggle(ctk.CTkButton):
    """Square ON / OFF toggle."""
    def __init__(self, master, on=True, command=None, **kw):
        self.is_on, self.on_flip = on, command
        super().__init__(master, text="", width=48, height=24, corner_radius=12, border_width=1,
                         font=("Segoe UI", 9, "bold"), command=self._flip, **kw)
        self._paint()

    def _paint(self):
        on = self.is_on
        self.configure(text="ON" if on else "OFF", fg_color=ACCENT if on else PANEL,
                       hover_color=ACCENT_HI if on else EMPTY, text_color=INK if on else MUTED,
                       border_color=ACCENT if on else BORDER)

    def _flip(self):
        self.is_on = not self.is_on
        self._paint()
        if self.on_flip:
            self.on_flip(self.is_on)

    def set_state(self, on):
        """Show a state read from Windows, without firing the click callback."""
        self.is_on = bool(on)
        self._paint()

    def get(self):
        return self.is_on


def button(parent, text, primary=False, **kw):
    kw.setdefault("height", 36)
    if primary:
        return ctk.CTkButton(parent, text=text, corner_radius=RADIUS_S,
                             font=("Segoe UI", 10, "bold"), fg_color=ACCENT,
                             hover_color=ACCENT_HI, text_color=INK, **kw)
    return ctk.CTkButton(parent, text=text, corner_radius=RADIUS_S, font=("Segoe UI", 10),
                         border_width=1,
                         border_color=BORDER, fg_color="transparent", hover_color=EMPTY,
                         text_color=TEXT, **kw)


def checkbox(parent, text, **kw):
    return ctk.CTkCheckBox(parent, text=text, corner_radius=3, border_width=1, font=MONO,
                           fg_color=ACCENT, hover_color=ACCENT, border_color=MUTED,
                           checkmark_color=INK, text_color=TEXT, **kw)


def field(parent, placeholder=""):
    entry = ctk.CTkEntry(parent, corner_radius=RADIUS_S, border_width=1, border_color=BORDER,
                         fg_color=FIELD, text_color=TEXT, font=MONO, height=32,
                         placeholder_text=placeholder, placeholder_text_color=MUTED)
    entry.bind("<FocusIn>", lambda e: entry.configure(border_color=ACCENT), add="+")
    entry.bind("<FocusOut>", lambda e: entry.configure(border_color=BORDER), add="+")
    return entry


# ------------------------------------------------------------ sidebar
# names in the rail, in display order, mapped to the page builder method each one calls.
# The layout test builds the same rows from this dict, so the two cannot drift apart.
# layout facts the rail test builds at: the smallest supported window, the rail's fixed
# width, and the bottom bar's share of the height
MIN_WIDTH, MIN_HEIGHT = 1000, 620
RAIL_WIDTH = 224
STATUS_BAR_HEIGHT = 30

# One table owns each page's builder, rail section, number and page-header copy. The rail,
# the ghost numbers, the nav locks and the tests all read from it, so they cannot drift.
PAGE_META = {
    "OVERVIEW": {"build": "pg_overview", "section": "MONITOR", "no": 1,
                 "eyebrow": "LIVE TELEMETRY", "title": "OVERVIEW", "scroll": True},
    "GAME MODE": {"build": "pg_game", "section": "TUNE", "no": 2,
                  "eyebrow": "PERFORMANCE", "title": "GAME MODE", "scroll": True},
    "PROFILES": {"build": "pg_profiles", "section": "TUNE", "no": 3,
                 "eyebrow": "AUTOMATION", "title": "PROFILES", "scroll": True},
    "DISPLAY": {"build": "pg_display", "section": "TUNE", "no": 4,
                "eyebrow": "COLOR", "title": "DISPLAY", "scroll": True},
    "NETWORK": {"build": "pg_network", "section": "MAINTAIN", "no": 5,
                "eyebrow": "CONNECTIVITY", "title": "NETWORK", "scroll": True},
    "DISK": {"build": "pg_disk", "section": "MAINTAIN", "no": 6,
             "eyebrow": "STORAGE", "title": "DISK ANALYZER", "scroll": True},
    "CLEANER": {"build": "pg_clean", "section": "MAINTAIN", "no": 7,
                "eyebrow": "MAINTENANCE", "title": "CLEANER"},
    "BACKGROUND": {"build": "pg_background", "section": "MAINTAIN", "no": 8,
                   "eyebrow": "PROCESSES", "title": "BACKGROUND"},
    "STARTUP": {"build": "pg_start", "section": "MAINTAIN", "no": 9,
                "eyebrow": "BOOT", "title": "STARTUP"},
    "LICENSE": {"build": "pg_license", "section": "SYSTEM", "no": 10,
                "eyebrow": "ACCOUNT", "title": "LICENSE", "scroll": True},
    # dev-only row, added by App after the shipped pages; listed here so its number,
    # section and header stay in the same table as everything else
    "DEV TOOLS": {"build": "pg_dev", "section": "SYSTEM", "no": 11,
                  "eyebrow": "INTERNAL", "title": "DEV TOOLS", "scroll": True},
}
PAGE_BUILDERS = {name: meta["build"] for name, meta in PAGE_META.items()
                 if name != "DEV TOOLS"}
SCROLLED_PAGES = frozenset(name for name, meta in PAGE_META.items() if meta.get("scroll"))


def nav_section(name):
    return PAGE_META.get(name, {}).get("section", "MORE")


def build_sidebar(app, builders):
    """Build the left rail and its nav rows; returns (rail frame, COPY DIAGNOSTICS label).

    Kept out of App.__init__ so the headless layout test can build the real rail in a
    1000x620 window - the app's minimum size - and check the link is actually on screen.
    """
    side = ctk.CTkFrame(app, width=RAIL_WIDTH, corner_radius=0, fg_color=PANEL,
                        border_width=1, border_color=BORDER)
    side.grid(row=0, column=0, sticky="ns")
    side.pack_propagate(False)

    brand = ctk.CTkFrame(side, fg_color="transparent")
    brand.pack(anchor="w", padx=18, pady=(22, 0))
    mark = tk.Canvas(brand, width=26, height=26, bg=PANEL, highlightthickness=0)
    draw_brand_mark(mark, 26, PANEL)
    mark.pack(side="left")
    ctk.CTkLabel(brand, text=APP_NAME, font=WORDMARK, text_color=TEXT).pack(
        side="left", padx=(9, 0))
    tag = ctk.CTkFrame(side, fg_color="transparent")
    tag.pack(anchor="w", padx=19, pady=(2, 12))
    app.pulse_dot = tk.Canvas(tag, width=6, height=6, bg=PANEL, highlightthickness=0)
    app.pulse_dot.pack(side="left", pady=1)
    app.pulse_id = app.pulse_dot.create_oval(1, 1, 5, 5, fill=ACCENT, outline="")
    app.pulse_on = True
    ctk.CTkLabel(tag, text=" " + APP_TAGLINE, font=EYEBROW, text_color=MUTED,
                 height=12).pack(side="left")

    app.pages, app.nav = {}, {}
    section, first = None, True
    for name, build in builders.items():
        no = PAGE_META[name]["no"]
        if name in SCROLLED_PAGES:
            page = ctk.CTkScrollableFrame(app, fg_color="transparent", corner_radius=0,
                                          scrollbar_fg_color=BG, scrollbar_button_color=BORDER,
                                          scrollbar_button_hover_color=MUTED)
        else:
            page = ctk.CTkFrame(app, fg_color="transparent", corner_radius=0)
        app.pages[name] = page
        build(page)
        group = nav_section(name)
        if group != section:
            section = group
            ctk.CTkLabel(side, text=group, font=EYEBROW, text_color=MUTED, height=14).pack(
                anchor="w", padx=22, pady=((2 if first else 8), 3))
            first = False
        row = ctk.CTkFrame(side, fg_color="transparent", corner_radius=0, height=32)
        row.pack(fill="x")
        strip = ctk.CTkFrame(row, width=2, height=32, corner_radius=0, fg_color=PANEL)
        strip.pack(side="left", fill="y")
        b = ctk.CTkButton(row, text=f"{no:02d}   {name}", anchor="w", height=32, corner_radius=0,
                          font=("Segoe UI", 10), fg_color="transparent", hover_color=EMPTY,
                          text_color=MUTED,
                          command=lambda n=name: app.show(n))
        b.pack(side="left", fill="x", expand=True)
        app.nav[name] = (b, strip)

    # pinned to the sidebar, not the bottom bar: the bar's right side is shared with
    # the update and undo labels, and a diagnostics link packed there is squeezed to
    # nothing whenever an update is offered - exactly when support is most needed
    access = app.access_label() if callable(getattr(app, "access_label", None)) else "DEV BUILD"
    app.access_lbl = ctk.CTkLabel(side, text=f"V{APP_VERSION}   ·   {access}",
                                  font=DATA_S, text_color=MUTED, height=12)
    app.access_lbl.pack(side="bottom", anchor="w", padx=20, pady=(0, 10))
    diag_lbl = ctk.CTkLabel(side, text="COPY DIAGNOSTICS", font=MONO_S, text_color=MUTED,
                            cursor="hand2", height=14)
    diag_lbl.pack(side="bottom", anchor="w", padx=20, pady=(0, 6))
    diag_lbl.bind("<Button-1>", lambda e: app.copy_diagnostics())
    diag_lbl.bind("<Enter>", lambda e: diag_lbl.configure(text_color=TEXT))
    diag_lbl.bind("<Leave>", lambda e: diag_lbl.configure(text_color=MUTED))
    ctk.CTkFrame(side, height=1, fg_color=BORDER).pack(side="bottom", fill="x", padx=20,
                                                      pady=(0, 8))
    return side, diag_lbl


# ------------------------------------------------------------ app
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(1180, max(MIN_WIDTH, sw - 120))
        h = min(760, max(MIN_HEIGHT, sh - 140))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 24)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(MIN_WIDTH, MIN_HEIGHT)
        self.configure(fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        try:
            self.iconbitmap(resource_path("spaceflex.ico"))
        except Exception:
            pass
        self.prev_plan = None
        self.prev_game_mode = None
        self._gm_saved = False
        self.journal_id = None
        self.undo_entry = None
        self._journal_failed = False
        # ACTIVATE and RESTORE both run in workers and share this lock, so neither can
        # write the power plan or Game Mode while the other is mid-write. The Tk thread
        # never takes it - that was what froze RESTORE during a boost.
        self._boost_gen = 0
        self._boost_lock = threading.Lock()
        # how many boost workers are still applying their tweaks (Tk thread only). Counted, not
        # a flag: RESTORE and a newer ACTIVATE bump _boost_gen, and a flag keyed on it would
        # stay on after a cancelled worker and stop self-firing for the rest of the session.
        self._boost_active = 0
        self.bench_cells = []
        self._closing = False
        self._diag_after = None
        self.settings = load_settings()
        self._start_toggles = []
        self._autostart_state = bool(self.settings.get("display", {}).get("autostart", False))
        self._autostart_busy = False
        self._tray = None
        self._quitting = False
        # the last probe answer, kept in settings so a crash before detection still reports
        # the adapter the machine had last time
        self._gpu_label = self.settings.get("gpu") or "UNKNOWN"
        self.trial_start, self.trial_seen = trial_anchor(self.settings)
        self.lic = load_license()
        self.access = self.compute_access()
        remember_secret(self.lic.get("key"), self.lic.get("email"))
        log_event(f"launch {APP_VERSION}" + (" frozen" if getattr(sys, "frozen", False) else ""))
        self._upd_busy = False
        self.update_info = None
        self.dv = {**DISPLAY_DEFAULTS, **self.settings.get("display", {}).get("values", {})}
        self.effect = ColorEffect()
        self._dj = self._sj = None
        self._scan_gen, self._scan_busy = {}, {}
        self._cpu_times = psutil.cpu_times()   # baseline, so the first tick reports a real value
        self._tick_top = []
        self.after_img = None
        # self-firing profiles: the watcher thread reads only _watch, a plain snapshot, and
        # hands process names back through safe_after(). Profiles and toggles stay Tk-owned.
        self._watch = ()
        self._auto_seen = {}        # image name -> consecutive polls seen; 2 fires a profile
        self._auto_primed = False
        # auto-applied profiles waiting for their game to exit before RESTORE runs
        self._auto_sessions = []
        self._auto_restore_pending = False
        self._auto_restore_label = ""

        builders = {name: getattr(self, method) for name, method in PAGE_BUILDERS.items()}
        if devtools_enabled():
            builders["DEV TOOLS"] = self.pg_dev
        _, self.diag_lbl = build_sidebar(self, builders)

        self.refresh_nav_locks()
        bar = ctk.CTkFrame(self, height=STATUS_BAR_HEIGHT, corner_radius=0, fg_color=BAR_BG)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        bar.grid_propagate(False)
        ctk.CTkFrame(bar, height=1, corner_radius=0, fg_color=BORDER).pack(side="top", fill="x")
        inner = ctk.CTkFrame(bar, fg_color="transparent", corner_radius=0)
        inner.pack(fill="both", expand=True)
        ctk.CTkLabel(inner, text=APP_NAME, font=("Segoe UI", 9, "bold"),
                     text_color=ACCENT).pack(side="left", padx=(14, 10))
        self.status = ctk.CTkLabel(inner, text="", font=DATA_S, text_color=MUTED)
        self.status.pack(side="left")
        self.upd_lbl = ctk.CTkLabel(inner, text="", font=DATA_S, text_color=ACCENT, cursor="hand2")
        self.upd_lbl.pack(side="right", padx=(0, 10))
        self.upd_lbl.bind("<Button-1>", lambda e: self.install_update())
        self.undo_lbl = ctk.CTkLabel(inner, text="", font=DATA_S, text_color=ACCENT, cursor="hand2")
        self.undo_lbl.pack(side="right", padx=(0, 10))
        self.undo_lbl.bind("<Button-1>", lambda e: self.undo_last_session())
        self.clock = ctk.CTkLabel(inner, text="", font=DATA_S, text_color=TEXT)
        self.clock.pack(side="right", padx=14)

        self.show("OVERVIEW")
        self.after(1200, self.check_pending_undo)
        self.after(400, self.tick)
        self.after(500, self.pulse)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self._poll_tray)
        if self.tray_enabled():
            self.start_tray()
        self._sync_tray_toggle()
        self._update_tray_note()
        self.after(120, self.refresh_autostart)
        threading.Thread(target=self.watch_games, daemon=True).start()
        self.after(900, lambda: self.refresh_display(save=False))
        self.after(1400, self.check_license)
        if UPDATE_CONFIG["check_on_start"]:
            self.after(3500, self.check_updates)
        if "--minimized" in sys.argv:
            self.after(300, self._start_minimized)
        else:
            self.boot_sequence()

    def pulse(self):
        self.pulse_on = not self.pulse_on
        self.pulse_dot.itemconfig(self.pulse_id, fill=ACCENT if self.pulse_on else EMPTY)
        self.after(650, self.pulse)

    def boot_sequence(self):
        ov = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        ov.place(x=0, y=0, relwidth=1, relheight=1)
        box = ctk.CTkFrame(ov, fg_color="transparent")
        box.place(relx=0.5, rely=0.47, anchor="center")
        mark = tk.Canvas(box, width=64, height=64, bg=BG, highlightthickness=0)
        draw_brand_mark(mark, 64, BG)
        mark.pack()
        ctk.CTkLabel(box, text=APP_NAME, font=("Segoe UI", 38, "bold"),
                     text_color=TEXT).pack(pady=(10, 0))
        ctk.CTkLabel(box, text=APP_TAGLINE, font=EYEBROW, text_color=MUTED).pack(pady=(3, 18))
        bar = tk.Canvas(box, width=240, height=2, bg=EMPTY, highlightthickness=0)
        bar.pack()
        fill = bar.create_rectangle(0, 0, 0, 2, fill=ACCENT, outline="")
        note = ctk.CTkLabel(box, text="", font=DATA_S, text_color=MUTED)
        note.pack(pady=(10, 0))

        def step(i=0):
            if self._closing:
                return
            bar.coords(fill, 0, 0, 240 * min(i / 24, 1), 2)
            if i < 24:
                self.after(26, lambda: step(i + 1))
            else:
                note.configure(text=f"VERSION {APP_VERSION}   ·   READY")
                self.after(260, ov.destroy)
        step()

    def safe_after(self, func):
        # background threads call this instead of self.after(0, ...) so a thread
        # that finishes after the window has started closing can't raise
        # "main thread is not in main loop"
        # Returns False when the callback was dropped so the worker can undo any
        # bookkeeping it set up for that callback.
        if self._closing:
            return False
        try:
            self.after(0, func)
            return True
        except (RuntimeError, tk.TclError):
            return False                # window already destroyed - nothing left to update

    def background_scan(self, kind, work, done, skip_if_busy=False):
        # psutil walks and subprocess calls belong here, not on the Tk thread; done()
        # runs on the Tk thread and is dropped if a newer scan of the same kind started.
        # skip_if_busy guards the optional long walk; the CPU readout is dispatched
        # unconditionally so it keeps its 2-second cadence while the top-5 walk is busy.
        if skip_if_busy and self._scan_busy.get(kind):
            return
        gen = self._scan_gen.get(kind, 0) + 1
        self._scan_gen[kind] = gen
        self._scan_busy[kind] = True

        def runner():
            try:
                result = work()
            except Exception:
                result = None

            def apply():
                if self._scan_gen.get(kind) == gen:     # a newer scan took over otherwise
                    self._scan_busy[kind] = False
                    done(result)

            if not self.safe_after(apply):
                # The callback can never run, so release the flag from here instead.
                # Otherwise a dropped dispatch leaves the page stuck on SCANNING with its
                # buttons disabled, and skip_if_busy freezes the top-5 refresh for good.
                if self._scan_gen.get(kind) == gen:
                    self._scan_busy[kind] = False

        threading.Thread(target=runner, daemon=True).start()

    def show(self, name):
        if name != "LICENSE" and name in PREMIUM_PAGES and self.access == "expired":
            if hasattr(self, "lic_notice"):
                self.refresh_access()
                self.lic_notice.configure(
                    text=f"{name} IS PART OF THE FULL VERSION - ENTER YOUR LICENSE KEY BELOW.")
            name = "LICENSE"
        for n, p in self.pages.items():
            p.grid_forget()
            b, strip = self.nav[n]
            on = n == name
            b.configure(text_color=TEXT if on else MUTED, fg_color=ACTIVE if on else "transparent",
                        font=("Segoe UI", 10, "bold") if on else ("Segoe UI", 10))
            strip.configure(fg_color=ACCENT if on else PANEL)
        self.pages[name].grid(row=0, column=1, sticky="nsew")
        if name == "BACKGROUND" and hasattr(self, "bg_list"):
            self.refresh_background()
        if name == "GAME MODE" and hasattr(self, "sw_plan"):
            self.after(10, self.refresh_game_state)
        if name == "PROFILES" and hasattr(self, "pf_list"):
            self.after(10, self.refresh_gpu_badges)

    def head(self, fr, page, sub):
        meta = PAGE_META[page]
        idx, eyebrow, title = f"{meta['no']:02d}", meta["eyebrow"], meta["title"]
        wrap = ctk.CTkFrame(fr, fg_color="transparent")
        wrap.pack(fill="x", padx=26, pady=(20, 0))
        ghost = ctk.CTkLabel(wrap, text=idx, font=GHOST_FONT, text_color=GHOST)
        ghost.pack(side="right", anchor="n", padx=(12, 2))
        left = ctk.CTkFrame(wrap, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)
        kick = ctk.CTkFrame(left, fg_color="transparent")
        kick.pack(anchor="w", pady=(2, 5))
        ctk.CTkFrame(kick, width=16, height=2, fg_color=ACCENT, corner_radius=0).pack(
            side="left", pady=(1, 0))
        ctk.CTkLabel(kick, text="  " + eyebrow, font=EYEBROW, text_color=ACCENT,
                     height=12).pack(side="left")
        ctk.CTkLabel(left, text=title, font=DISPLAY, text_color=TEXT,
                     height=38).pack(anchor="w")
        ctk.CTkLabel(left, text=sub, font=MONO_S, text_color=MUTED,
                     height=14).pack(anchor="w", pady=(2, 0))
        rule = ctk.CTkFrame(fr, height=2, fg_color=BORDER, corner_radius=0)
        rule.pack(fill="x", padx=26, pady=(14, 10))
        ctk.CTkFrame(rule, width=54, height=2, fg_color=ACCENT, corner_radius=0).pack(side="left")

    def panel(self, parent, title, pack=True, accent=None):
        f = ctk.CTkFrame(parent, corner_radius=RADIUS, fg_color=PANEL, border_width=1,
                         border_color=BORDER)
        if accent:
            ctk.CTkFrame(f, height=2, fg_color=accent, corner_radius=0).pack(
                fill="x", padx=1, pady=(1, 0))
        head = ctk.CTkFrame(f, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 0))
        ctk.CTkFrame(head, width=6, height=6, fg_color=ACCENT, corner_radius=0).pack(
            side="left", pady=(3, 0))
        ctk.CTkLabel(head, text="  " + title.upper(), font=("Segoe UI", 9, "bold"),
                     text_color=TEXT, height=14).pack(side="left")
        ctk.CTkFrame(f, height=1, corner_radius=0, fg_color=BORDER).pack(
            fill="x", padx=16, pady=(9, 8))
        if pack:
            f.pack(fill="x", padx=26, pady=6)
        return f

    # ---- overview
    def pg_overview(self, fr):
        self.head(fr, "OVERVIEW", "LIVE SYSTEM TELEMETRY")
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=21, pady=(2, 0))
        self.gauge = {}
        for n, tint in (("CPU", ACCENT), ("MEMORY", LINE2), ("DISK", MUTED)):
            p = self.panel(row, n, pack=False, accent=tint)
            p.pack(side="left", expand=True, fill="x", padx=5)
            v = ctk.CTkLabel(p, text="0%", font=("Segoe UI", 34, "bold"), text_color=TEXT)
            v.pack(anchor="w", padx=16, pady=(2, 0))
            bar = SegBar(p)
            bar.pack(fill="x", padx=16, pady=(6, 4))
            d = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED, height=14)
            d.pack(anchor="w", padx=16, pady=(0, 11))
            self.gauge[n] = (v, bar, d)

        row2 = ctk.CTkFrame(fr, fg_color="transparent")
        row2.pack(fill="x", padx=21)
        p = self.panel(row2, "System info", pack=False)
        p.pack(side="left", expand=True, fill="both", padx=5)
        info = ctk.CTkFrame(p, fg_color="transparent")
        info.pack(fill="x", padx=16, pady=(0, 14))
        self.gpu_lbl = None
        for label, val in (("HOST", socket.gethostname()),
                           ("OS", f"{platform.system()} {platform.release()}"),
                           ("CPU", (platform.processor() or "UNKNOWN")[:34])):
            r = ctk.CTkFrame(info, fg_color="transparent")
            r.pack(fill="x", pady=2)
            ctk.CTkLabel(r, text=label, font=EYEBROW, text_color=MUTED, width=52,
                         height=18, anchor="w").pack(side="left")
            ctk.CTkLabel(r, text=val, font=MONO, text_color=TEXT, height=20,
                         anchor="w").pack(side="left")
        r = ctk.CTkFrame(info, fg_color="transparent")
        r.pack(fill="x", pady=2)
        ctk.CTkLabel(r, text="GPU", font=EYEBROW, text_color=MUTED, width=52,
                     height=18, anchor="w").pack(side="left")
        self.gpu_lbl = ctk.CTkLabel(r, text="DETECTING...", font=MONO, text_color=TEXT,
                                    height=20, anchor="w")
        self.gpu_lbl.pack(side="left")
        # start detection from the loop, not during construction: a probe that answers
        # before mainloop() is running has its after(0, ...) dropped, which left the label
        # on DETECTING... until the watchdog replaced a good answer with UNKNOWN
        self.after(60, self._start_gpu_detect)
        self.after(5200, self._gpu_watchdog)

        p = self.panel(row2, "RAM optimizer", pack=False)
        p.pack(side="left", expand=True, fill="both", padx=5)
        r = ctk.CTkFrame(p, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=(2, 6))
        button(r, "OPTIMIZE RAM", primary=True, width=160,
               command=self.optimize_ram).pack(anchor="w")
        self.ram_status = ctk.CTkLabel(p, text="TRIMS IDLE MEMORY BACK TO WINDOWS", font=MONO_S,
                                       text_color=MUTED, wraplength=240, justify="left")
        self.ram_status.pack(anchor="w", padx=16, pady=(4, 8))
        bgrow = ctk.CTkFrame(p, fg_color="transparent")
        bgrow.pack(fill="x", padx=16, pady=(0, 14))
        self.ov_start = Toggle(bgrow, on=self._autostart_state)
        self.ov_start.pack(side="left")
        self.ov_start.on_flip = self.set_autostart
        self._start_toggles.append(self.ov_start)
        ctk.CTkLabel(bgrow, text="START WITH WINDOWS", font=MONO_S, text_color=MUTED).pack(
            side="left", padx=(10, 0))

        row3 = ctk.CTkFrame(fr, fg_color="transparent")
        row3.pack(fill="x", padx=21)
        row3.grid_columnconfigure(0, weight=3)
        row3.grid_columnconfigure(1, weight=2)
        p = self.panel(row3, "System history", pack=False)
        p.grid(row=0, column=0, sticky="nsew", padx=5)
        legend = ctk.CTkFrame(p, fg_color="transparent")
        legend.pack(fill="x", padx=16, pady=(0, 4))
        for label, col in (("CPU", ACCENT), ("MEMORY", LINE2)):
            dot = tk.Canvas(legend, width=6, height=6, bg=PANEL, highlightthickness=0)
            dot.create_oval(0, 0, 5, 5, fill=col, outline="")
            dot.pack(side="left", pady=(2, 0))
            ctk.CTkLabel(legend, text="  " + label, font=EYEBROW, text_color=MUTED).pack(
                side="left", padx=(0, 14))
        self.graph = Graph(p)
        self.graph.pack(fill="x", padx=16, pady=(2, 14))

        p = self.panel(row3, "Top memory consumers", pack=False)
        p.grid(row=0, column=1, sticky="nsew", padx=5)
        self.toprows, self.topbars = [], []
        for i in range(5):
            r = ctk.CTkFrame(p, fg_color="transparent")
            r.pack(fill="x", padx=16, pady=(4, 0))
            line = ctk.CTkFrame(r, fg_color="transparent")
            line.pack(fill="x")
            ctk.CTkLabel(line, text=f"{i + 1:02d}", font=DATA_S, text_color=MUTED,
                         width=24, height=18, anchor="w").pack(side="left")
            a = ctk.CTkLabel(line, text="", font=MONO, text_color=TEXT, height=18, anchor="w")
            a.pack(side="left", fill="x", expand=True)
            b = ctk.CTkLabel(line, text="", font=DATA_S, text_color=ACCENT, height=18, anchor="e")
            b.pack(side="right")
            meter = Meter(r)
            meter.pack(fill="x", padx=(24, 0), pady=(3, 0))
            self.toprows.append((a, b))
            self.topbars.append(meter)
        ctk.CTkLabel(p, text="").pack(pady=3)

    def _start_gpu_detect(self):
        threading.Thread(target=self._detect_gpu, daemon=True).start()

    def _detect_gpu(self):
        try:
            name = gpu_name()
        except Exception:
            name = "UNKNOWN"
        self.safe_after(lambda: self._show_gpu(name[:GPU_LABEL_MAX]))

    def _show_gpu(self, text):
        self.gpu_lbl.configure(text=text)
        self._gpu_label = text
        if text != "UNKNOWN" and self.settings.get("gpu") != text:
            self.settings["gpu"] = text
            save_settings(self.settings)

    def _gpu_watchdog(self):
        # If detection somehow still has DETECTING... after ~5.2s, the probe budget
        # (wmic 1.0s + CIM 1.5s, plus up to 2x0.5s kill-waits ≈ 4.2s) plus scheduling
        # overruns should have cleared it. Force UNKNOWN so OVERVIEW cannot stay stuck.
        if not self._closing and self.gpu_lbl.cget("text") == "DETECTING...":
            self.gpu_lbl.configure(text="UNKNOWN")

    def optimize_ram(self):
        self.ram_status.configure(text="OPTIMIZING...")
        threading.Thread(target=self._ram_worker, daemon=True).start()

    def _ram_worker(self):
        n, freed = trim_ram()
        if n:
            # "released" is measured working set we actually took back, not a system delta
            text = (f"TRIMMED {n} PROCESSES - {fmt(freed)} OF WORKING SET RELEASED" if freed
                    else f"TRIMMED {n} PROCESSES - NO MEASURABLE CHANGE")
        else:
            text = "NOTHING TRIMMED - TRY RUNNING AS ADMINISTRATOR"
        self.safe_after(lambda: self.ram_status.configure(text=text))

    def tick(self):
        if self.access in ("trial", "expired"):
            new = self.compute_access()
            if new != self.access:
                self.refresh_access()
        mem = psutil.virtual_memory()
        cpu = getattr(self, "_last_cpu", 0.0)
        try:
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/")
        except Exception:
            disk = None
        data = {"CPU": (cpu, f"{psutil.cpu_count()} THREADS"),
                "MEMORY": (mem.percent, f"{fmt(mem.used)} / {fmt(mem.total)}")}
        if disk:
            data["DISK"] = (disk.percent, f"{fmt(disk.free)} FREE")
        self.flash = not getattr(self, "flash", False)
        for n, (pct, txt) in data.items():
            v, bar, d = self.gauge[n]
            v.configure(text=f"{pct:.0f}%",
                       text_color=(ALERT if (pct >= 90 and self.flash) else TEXT))
            bar.set(pct)
            d.configure(text=txt)
        self.graph.push(cpu, mem.percent)
        self.background_scan("cpu", self._tick_cpu_work, self._tick_cpu_done)
        self.background_scan("top", top_consumers, self._show_top, skip_if_busy=True)
        self.status.configure(text=f"CPU {cpu:02.0f}%    MEM {mem.percent:02.0f}%    "
                                   f"ADMIN {'YES' if is_admin() else 'NO'}    ·    {self.access_label()}")
        uptime = int(time.time() - psutil.boot_time())
        self.clock.configure(text=f"{time.strftime('%H:%M')}   ·   UP "
                                   f"{uptime // 3600:02d}:{uptime % 3600 // 60:02d}")
        self.after(TICK_MS, self.tick)

    def _show_top(self, rows):
        rows = rows or []
        top = max((ram for _name, ram in rows), default=0) or 1
        for i, ((a, b), (name, ram)) in enumerate(zip(self.toprows, rows)):
            a.configure(text=name)
            b.configure(text=fmt(ram))
            self.topbars[i].set(ram / top * 100)
        for i in range(len(rows), len(self.toprows)):
            a, b = self.toprows[i]
            a.configure(text="")
            b.configure(text="")
            self.topbars[i].set(0)

    def _tick_cpu_work(self):
        # one sample per tick, measured against the previous one, so the window is the
        # whole TICK_MS tick rather than a fixed one second
        now = psutil.cpu_times()
        prev, self._cpu_times = self._cpu_times, now
        return cpu_busy_percent(prev, now)

    def _tick_cpu_done(self, cpu):
        if cpu is not None:
            self._last_cpu = cpu


    # ---- game mode
    def pg_game(self, fr):
        self.head(fr, "GAME MODE", "FREE RESOURCES BEFORE YOU PLAY. EVERYTHING IS REVERSIBLE.")
        p = self.panel(fr, "System tweaks")
        # built OFF and filled in from the real system state whenever the page opens,
        # so it never claims a tweak is on when Windows is not actually running it
        self.sw_plan = self._toggle_row(p, "High Performance power plan", on=False)
        self.sw_gm = self._toggle_row(p, "Windows Game Mode", on=False)

        p = self.panel(fr, "Close background apps  (save your work first)")
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x", padx=14)
        button(top, "REFRESH", width=90, command=self.refresh_apps).pack(side="right")
        self.app_frame = ctk.CTkScrollableFrame(p, height=110, fg_color="transparent", corner_radius=0)
        self.app_frame.pack(fill="x", padx=8, pady=(4, 10))
        self.app_vars = {}

        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=26, pady=8)
        button(row, "ACTIVATE", primary=True, width=150, command=self.activate).pack(side="left")
        button(row, "RESTORE", width=110, command=self.restore).pack(side="left", padx=10)
        self.game_status = ctk.CTkLabel(row, text="", font=MONO_S, text_color=MUTED)
        self.game_status.pack(side="left", padx=8)

        p = self.panel(fr, "Boost a running game  (CPU priority: high)")
        r = ctk.CTkFrame(p, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(0, 14))
        self.game_menu = ctk.CTkOptionMenu(r, values=["(refresh)"], width=300, corner_radius=RADIUS_S, font=MONO,
                                           fg_color=EMPTY, button_color=BORDER, button_hover_color=MUTED,
                                           dropdown_font=MONO, text_color=TEXT)
        self.game_menu.pack(side="left")
        button(r, "BOOST", primary=True, width=100, command=self.boost).pack(side="left", padx=10)
        self.build_bench(fr)
        # scanned once the window's main loop owns the Tk queue: a worker's safe_after()
        # is silently dropped when it lands during __init__
        self.after(0, self.refresh_apps)

    def _toggle_row(self, parent, label, on=True):
        r = ctk.CTkFrame(parent, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(0, 10))
        t = Toggle(r, on=on)
        t.pack(side="left")
        ctk.CTkLabel(r, text=label, font=MONO, text_color=TEXT).pack(side="left", padx=(12, 0))
        return t

    def refresh_apps(self):
        for w in self.app_frame.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.app_frame, text="SCANNING...", font=MONO_S,
                     text_color=MUTED).pack(pady=12)
        self.background_scan("game", self._scan_game_apps, self._game_apps_done)

    @staticmethod
    def _scan_game_apps():
        # same safe list as the BACKGROUND page, one row per app
        names = [name for name, _ram in top_consumers(30)]
        return scan_closeable(), names

    def _game_apps_done(self, result):
        for w in self.app_frame.winfo_children():
            w.destroy()
        self.app_vars = {}
        found, names = result if result else ([], [])
        by_label = stoppable_by_label()
        for g in found:
            cb = checkbox(self.app_frame, f"{g['label']}   {fmt(g['ram'])}")
            cb.pack(anchor="w", pady=4, padx=6)
            self.app_vars[g["label"]] = (cb, by_label.get(g["label"], []))
        if not found:
            ctk.CTkLabel(self.app_frame,
                         text=("NO KNOWN BACKGROUND APPS RUNNING" if result is not None else
                               "COULD NOT READ THE PROCESS LIST"),
                         font=MONO_S, text_color=MUTED).pack(pady=12)
        self.game_menu.configure(values=names or ["(none)"])
        if names:
            self.game_menu.set(names[0])

    def activate(self):
        close = [n for cb, names in self.app_vars.values() if cb.get() for n in names]
        self.game_status.configure(text="MEASURING...")
        self.start_boost(self.sw_plan.get(), self.sw_gm.get(), close)

    def restore(self):
        """Undo exactly what ACTIVATE changed - nothing more, no stale values, no freeze.

        The undo runs in a worker: taking the boost lock on this thread would park the UI
        for as long as an in-flight ACTIVATE sits inside powercfg.
        """
        # checked before the generation bump: a second click has nothing left to undo, and
        # bumping here would cancel the undo the first click already started
        if not (self.prev_plan or self._gm_saved):
            self.game_status.configure(text="NOTHING TO RESTORE")
            self.refresh_game_state()
            return
        undo = {"plan": self.prev_plan, "gm": self._gm_saved, "gm_val": self.prev_game_mode}
        entry_id = self.journal_id
        self.prev_plan, self._gm_saved, self.prev_game_mode, self.journal_id = (
            None, False, None, None)
        self._boost_gen += 1        # stop an ACTIVATE that is still applying these tweaks
        log_event("restore requested")
        self.game_status.configure(text="RESTORING...")
        # counted like a boost: an auto fire must not cut a restore short and re-journal the
        # boosted plan it was about to give back
        self._run_worker(self._restore_worker, self._boost_gen, undo, entry_id)

    def _restore_worker(self, gen, undo, entry_id=None):
        # the lock now only ever serialises two workers, so a RESTORE during ACTIVATE waits
        # here instead of freezing the window; powercfg and winreg stay off the Tk thread
        done, failed, broke = [], [], False
        try:
            with self._boost_lock:
                if gen != self._boost_gen:      # a newer ACTIVATE owns the state now
                    return
                if undo["plan"]:
                    ok = powercfg("/setactive", undo["plan"]).returncode == 0
                    (done if ok else failed).append("POWER PLAN")
                if undo["gm"]:
                    # prev_game_mode may be None (never configured) - that deletes the value
                    ok = set_windows_game_mode(undo["gm_val"])
                    (done if ok else failed).append("GAME MODE")
        except Exception:
            broke = True
        finally:
            # also on the early return above, so a superseded restore cannot leave the count
            # stuck on and stop self-firing for the rest of the session
            self.safe_after(self._boost_done)
        parts = [f"RESTORED {x}" for x in done] + [f"COULD NOT RESTORE {x}" for x in failed]
        if broke:
            parts.append("RESTORE STOPPED PART WAY")
        text = "   |   ".join(parts) or "NOTHING TO RESTORE"
        kinds = {"POWER PLAN": "power_plan", "GAME MODE": "game_mode"}
        # only the items that actually went back leave the record; the rest stay on offer
        left = journal_items_done(entry_id, {kinds[k] for k in done}) if entry_id else None
        log_event("restore: " + text)
        self.safe_after(lambda: self.notify(text))
        self.safe_after(lambda: self.undo_badge(left))
        self.safe_after(self.refresh_game_state)

    # ---- undo of a change an earlier session left applied
    def check_pending_undo(self):
        """Offer to undo what a session that never got to RESTORE left behind."""
        self.background_scan("undo", self._pending_undo_scan, self._pending_undo_done)

    @staticmethod
    def _pending_undo_scan():
        entries = load_journal()
        if not entries:
            return None
        # live state is read off the Tk thread: powercfg and winreg do not belong on it
        return entries[-1], active_power_plan()[0], game_mode_state()

    def _pending_undo_done(self, result):
        if not result:
            return
        entry, plan, gm = result
        still = any((i.get("kind") == "power_plan" and plan and plan != i.get("was")) or
                    (i.get("kind") == "game_mode" and gm != i.get("was"))
                    for i in entry.get("items") or [])
        if not still:
            # already back where it started, so stop offering and forget the record
            journal_items_done(entry.get("id"), {"power_plan", "game_mode"})
            self.undo_badge(None)
            return
        self.undo_badge(entry, "LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO")

    def undo_last_session(self):
        entry = self.undo_entry
        if not entry:
            return
        undo = {"plan": None, "gm": False, "gm_val": None}
        for item in entry.get("items") or []:
            if item.get("kind") == "power_plan":
                undo["plan"] = item.get("was")
            elif item.get("kind") == "game_mode":
                undo["gm"], undo["gm_val"] = True, item.get("was")
        self.undo_lbl.configure(text="RESTORING...", text_color=MUTED)
        self._boost_gen += 1        # nothing in flight may write over this restore
        self._run_worker(self._restore_worker, self._boost_gen, undo, entry.get("id"))

    def undo_badge(self, entry, text="UNDO INCOMPLETE - CLICK TO RETRY"):
        """Point the bottom-bar offer at a pending entry, or clear it when nothing is left."""
        self.undo_entry = entry
        self.undo_lbl.configure(text=text if entry else "", text_color=ACCENT)

    def refresh_game_state(self):
        """Point the toggles at what Windows is actually doing, without blocking the UI."""
        if not hasattr(self, "sw_plan"):
            return

        def work():
            return active_power_plan(), bool(game_mode_state())

        def done(result):
            if not result or not hasattr(self, "sw_plan"):
                return
            (guid, name), gm = result
            self.sw_plan.set_state(is_high_performance(guid, name))
            self.sw_gm.set_state(gm)

        self.background_scan("gamestate", work, done)

    def boost(self):
        name = self.game_menu.get()
        hit = denied = 0
        name_l = name.lower()
        for p in psutil.process_iter(["pid", "name"]):
            if (p.info["name"] or "").lower() != name_l:
                continue
            try:
                proc = psutil.Process(p.info["pid"])
            except psutil.Error:
                continue
            try:
                if not proc.is_running():
                    continue
                proc.nice(psutil.HIGH_PRIORITY_CLASS)
                hit += 1
            except psutil.AccessDenied:
                denied += 1
            except psutil.NoSuchProcess:
                pass
            except Exception:
                pass
        if hit:
            text = f"{name.upper()} -> HIGH PRIORITY"
        elif denied:
            text = "ACCESS DENIED - GAME IS PROTECTED (ANTI-CHEAT?)"
        else:
            text = "PROCESS NOT FOUND - PRESS REFRESH"
        self.game_status.configure(text=text)

    # ---- benchmark + boost engine
    def build_bench(self, parent):
        p = self.panel(parent, "Benchmark  (before vs after)")
        g = ctk.CTkFrame(p, fg_color="transparent")
        g.pack(fill="x", padx=14, pady=(0, 12))
        for c, h in enumerate(("", "BEFORE", "AFTER", "CHANGE")):
            ctk.CTkLabel(g, text=h, font=MONO_S, text_color=MUTED, width=95 if c else 100,
                         anchor="e" if c else "w").grid(row=0, column=c, pady=(0, 4))
        cells = {}
        for r, (key, label) in enumerate((("free", "FREE RAM"), ("cpu", "CPU LOAD"),
                                          ("procs", "PROCESSES")), 1):
            ctk.CTkLabel(g, text=label, font=MONO, text_color=TEXT, width=100, anchor="w").grid(
                row=r, column=0, pady=2)
            for c in (1, 2, 3):
                lbl = ctk.CTkLabel(g, text="--", font=MONO, text_color=MUTED, width=95, anchor="e")
                lbl.grid(row=r, column=c)
                cells[(key, c)] = lbl
        self.bench_cells.append(cells)

    def show_bench(self, b, a):
        rows = {"free": (fmt(b["free"]), fmt(a["free"]), a["free"] - b["free"], True),
                "cpu": (f"{b['cpu']:.0f}%", f"{a['cpu']:.0f}%", a["cpu"] - b["cpu"], False),
                "procs": (str(b["procs"]), str(a["procs"]), a["procs"] - b["procs"], False)}
        for cells in self.bench_cells:
            for key, (bt, at, d, higher_better) in rows.items():
                if key == "free":
                    dt = ("+" if d >= 0 else "-") + fmt(abs(d))
                elif key == "cpu":
                    dt = f"{d:+.0f}%"
                else:
                    dt = f"{d:+d}"
                good = d > 0 if higher_better else d < 0
                color = MUTED if d == 0 else (ACCENT if good else ALERT)
                cells[(key, 1)].configure(text=bt)
                cells[(key, 2)].configure(text=at)
                cells[(key, 3)].configure(text=dt, text_color=color)

    def notify(self, text):
        for lbl in (self.game_status, self.pf_status):
            lbl.configure(text=text)

    def start_boost(self, plan, gm, close, launch=None, proc=None, gpu=None, tries=45):
        # record what ACTIVATE is about to change while we are still on the main thread,
        # so RESTORE always has something to put back even while the worker is running
        items = []
        if plan and not self.prev_plan:
            self.prev_plan = active_power_plan()[0] or None
            if self.prev_plan:
                items.append({"kind": "power_plan", "was": self.prev_plan})
        if gm and not self._gm_saved:
            self.prev_game_mode = game_mode_state()
            self._gm_saved = True
            items.append({"kind": "game_mode", "was": self.prev_game_mode, "to": True})
        self._journal_failed = False
        if items:
            # saved before the worker starts, so a crash mid-boost still leaves a record;
            # a failed write only costs that record, so it never blocks the activation
            self.journal_id = journal_add(items)
            self._journal_failed = self.journal_id is None
        names = ", ".join(sorted(close)[:8])
        log_event(f"boost start plan={int(bool(plan))} gm={int(bool(gm))} close={len(close)}"
                  + (f" [{names}]" if names else ""))
        self._boost_gen += 1                # supersede any boost still on the move
        self._run_worker(self._boost_worker, self._boost_gen, plan, gm, close, launch, proc, gpu,
                         tries)

    def _boost_worker(self, gen, plan, gm, close, launch, proc, gpu, tries):
        # powercfg, winreg and os.startfile can fail on a locked-down machine; anything
        # escaping here would leave the status stuck on MEASURING... with no report
        try:
            self._boost(gen, plan, gm, close, launch, proc, gpu, tries)
        except Exception:
            self.safe_after(lambda: self.notify(
                "BOOST FAILED PART WAY - SOME TWEAKS MAY NOT BE APPLIED"))
        finally:
            self.safe_after(self._boost_done)
            self.safe_after(self.refresh_apps)
            self.safe_after(self.refresh_game_state)

    def _boost_done(self):
        self._boost_active = max(0, self._boost_active - 1)
        if self._boost_active == 0 and getattr(self, "_auto_restore_pending", False):
            label = getattr(self, "_auto_restore_label", "GAME") or "GAME"
            finish = getattr(self, "_watch_restore_exited", None)
            if finish is not None:
                finish(label)

    def _run_worker(self, fn, *args):
        """Start a boost or restore worker, counted as in flight so self-firing waits."""
        self._boost_active += 1
        try:
            threading.Thread(target=fn, args=args, daemon=True).start()
        except Exception:
            self._boost_active -= 1     # the worker never runs, so no finish will ever arrive
            raise

    def _boost(self, gen, plan, gm, close, launch, proc, gpu, tries):
        def live():
            # RESTORE bumps the generation, so an in-flight boost stops before its next step
            return gen == self._boost_gen

        before = snapshot()
        msgs = []
        with self._boost_lock:              # checked and written as one step against RESTORE
            if not live():
                return
            if plan:
                msgs.append("POWER PLAN OK" if set_high_performance() else "POWER PLAN UNCHANGED")
            if gm:
                msgs.append("GAME MODE ON" if set_windows_game_mode(True) else "GAME MODE FAILED")
        if not live():
            return
        if gpu:
            # persistent Windows setting that RESTORE never undoes, so it stays outside the
            # lock - but only while this boost is still the current one
            msgs.append("GPU HIGH PERFORMANCE" if gpu_pref_set(gpu, True)
                        else "GPU PREFERENCE FAILED")
        closed = close_processes(set(close))
        if closed:
            msgs.append(f"{closed} PROCESSES CLOSED")
        time.sleep(3)
        if not live():
            return
        after = snapshot()                      # measured before the game starts, so it is a fair comparison
        self.safe_after(lambda: self.show_bench(before, after))
        if launch and live():
            try:
                os.startfile(launch)
                msgs.append("GAME LAUNCHED")
            except Exception:
                msgs.append("LAUNCH FAILED")
        text = "  ".join(msgs) or "NOTHING SELECTED"
        if self._journal_failed:
            text += "   |   UNDO NOT SAVED"
        log_event("boost: " + text)
        self.safe_after(lambda: self.notify(text))
        if proc and live():
            # (tries - 1) sleeps of 2 s between attempts: 45 for a LAUNCH (~88 s, the game may
            # still be starting), 3 for a self-fired profile (~4 s), so a protected game cannot
            # hold the in-flight guard and defer every other profile's fire
            for attempt in range(tries):
                if not live():
                    break
                if set_priority(proc):
                    done = text + f"  {proc.upper()} -> HIGH PRIORITY"
                    self.safe_after(lambda: self.notify(done))
                    break
                if attempt < tries - 1:         # no trailing sleep before reporting the miss
                    time.sleep(2)
            else:
                miss = text + "  PRIORITY NOT SET (PROTECTED OR NOT READY)"
                self.safe_after(lambda: self.notify(miss))

    # ---- profiles
    def pg_profiles(self, fr):
        self.head(fr, "PROFILES", "ONE-CLICK SETUPS PER GAME. SAVED ON THIS PC.")
        self.profiles = load_profiles()
        p = self.panel(fr, "Saved profiles")
        self.pf_list = ctk.CTkFrame(p, fg_color="transparent")
        self.pf_list.pack(fill="x", padx=14, pady=(0, 6))
        self.pf_status = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED)
        self.pf_status.pack(anchor="w", padx=14, pady=(0, 10))
        self.watch_on = self._toggle_row(
            p, "Watch for games and apply their profile automatically",
            on=bool(self.settings.get("profiles", {}).get("watch")))
        self.watch_on.on_flip = self.set_watch
        ctk.CTkLabel(p, text="ONLY PROFILES WITH AUTO TICKED FIRE. AUTO NEVER CLOSES APPS OR "
                            "LAUNCHES ANYTHING.",
                     font=MONO_S, text_color=MUTED).pack(anchor="w", padx=14, pady=(0, 8))

        p = self.panel(fr, "Installed games")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.games_btn = button(row, "DETECT GAMES", primary=True, width=150,
                                command=self.detect_games)
        self.games_btn.pack(side="left")
        self.games_status = ctk.CTkLabel(row, text="STEAM, EPIC AND GOG LIBRARIES",
                                          font=MONO_S, text_color=MUTED)
        self.games_status.pack(side="left", padx=12)
        self.games_list = ctk.CTkScrollableFrame(
            p, height=110, fg_color="transparent", corner_radius=0,
            scrollbar_fg_color=BG, scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=MUTED)
        self.games_list.pack(fill="x", padx=8, pady=(0, 8))
        ctk.CTkLabel(self.games_list, text="PRESS DETECT GAMES TO FIND LOCAL INSTALLS",
                     font=MONO_S, text_color=MUTED).pack(anchor="w", padx=6, pady=8)

        p = self.panel(fr, "New profile")
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="x", padx=14, pady=(0, 10))
        body.grid_columnconfigure(1, weight=1)
        labels = ("TEMPLATE", "NAME", "GAME PROCESS", "LAUNCH (OPTIONAL)")
        for i, t in enumerate(labels):
            ctk.CTkLabel(body, text=t, font=MONO_S, text_color=MUTED, width=140, anchor="w").grid(
                row=i, column=0, pady=4)
        self.pf_tpl = ctk.CTkOptionMenu(body, values=["Custom"] + list(TEMPLATES), corner_radius=0,
                                        font=MONO, dropdown_font=MONO, fg_color=EMPTY,
                                        button_color=BORDER, button_hover_color=MUTED,
                                        text_color=TEXT, command=self.apply_template)
        self.pf_tpl.grid(row=0, column=1, sticky="w", pady=4)
        self.pf_name = field(body, "e.g. Fortnite")
        self.pf_name.grid(row=1, column=1, sticky="ew", pady=4)
        self.pf_proc = field(body, "process name from Task Manager, e.g. game.exe")
        self.pf_proc.grid(row=2, column=1, sticky="ew", pady=4)
        self.pf_path = field(body, "game .exe, shortcut or launcher link")
        self.pf_path.grid(row=3, column=1, sticky="ew", pady=4)
        button(body, "BROWSE", width=90, command=self.browse_game).grid(row=3, column=2, padx=(8, 0))

        self.pf_plan = self._toggle_row(p, "High Performance power plan")
        self.pf_gm = self._toggle_row(p, "Windows Game Mode")
        self.pf_boost = self._toggle_row(p, "Set game to high CPU priority")
        self.pf_gpu = self._toggle_row(p, "High performance GPU (game .exe only)", on=False)
        self.pf_gpu.on_flip = self.set_profile_gpu
        self.pf_auto = self._toggle_row(p, "Apply this profile when the game starts", on=False)
        self.pf_restore = self._toggle_row(p, "Restore when the game exits (auto only)", on=False)
        ctk.CTkLabel(p, text="THE GPU SETTING IS A WINDOWS GRAPHICS PREFERENCE - IT STAYS SET "
                             "UNTIL YOU TURN IT OFF, AND OFF MEANS LET WINDOWS DECIDE",
                     font=MONO_S, text_color=MUTED, wraplength=640, justify="left").pack(
            anchor="w", padx=14, pady=(0, 8))
        ctk.CTkLabel(p, text="CLOSE THESE APPS ON LAUNCH", font=MONO_S, text_color=MUTED).pack(
            anchor="w", padx=14, pady=(4, 4))
        grid = ctk.CTkScrollableFrame(p, height=150, fg_color="transparent", corner_radius=0,
                                      scrollbar_fg_color=BG, scrollbar_button_color=BORDER,
                                      scrollbar_button_hover_color=MUTED)
        grid.pack(fill="x", padx=8, pady=(0, 10))
        self.pf_close = {}
        by_label = stoppable_by_label()
        for i, label in enumerate(sorted(by_label)):
            cb = checkbox(grid, label)
            cb.grid(row=i // 3, column=i % 3, sticky="w", padx=(6, 24), pady=3)
            self.pf_close[label] = (cb, by_label[label])
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 14))
        button(row, "SAVE PROFILE", primary=True, width=160, command=self.save_profile).pack(side="left")

        self.build_bench(fr)
        self.render_profiles()

    def detect_games(self):
        """Scan local Steam, Epic and GOG libraries on a worker thread."""
        self.games_btn.configure(state="disabled")
        self.games_status.configure(text="SCANNING STEAM, EPIC AND GOG...", text_color=MUTED)
        self.background_scan("games", scan_game_libraries, self._games_done)

    def _games_done(self, result):
        try:
            self.games_btn.configure(state="normal")
        except Exception:
            pass
        for w in self.games_list.winfo_children():
            w.destroy()
        games = result if isinstance(result, list) else []
        if not games:
            self.games_status.configure(text="")
            ctk.CTkLabel(self.games_list, text="NO GAMES FOUND", font=MONO_S,
                         text_color=MUTED).pack(anchor="w", padx=6, pady=8)
            return
        self.games_status.configure(text=f"{len(games)} GAMES FOUND", text_color=ACCENT)
        for g in games:
            r = ctk.CTkFrame(self.games_list, fg_color="transparent")
            r.pack(fill="x", pady=3, padx=4)
            button(r, "USE", primary=True, width=64,
                   command=lambda g=g: self.use_detected_game(g)).pack(side="right")
            ctk.CTkLabel(r, text=str(g.get("name") or "").upper(), font=MONO_B,
                         text_color=TEXT).pack(side="left")
            ctk.CTkLabel(r, text=f"   {g.get('source', '')}   {g.get('process', '')}",
                         font=MONO_S, text_color=MUTED).pack(side="left")

    def use_detected_game(self, game):
        """Fill the profile fields from a detected game; the user still saves it."""
        exe = game.get("exe") or ""
        for entry, value in (
                (self.pf_name, game.get("name") or ""),
                (self.pf_proc, game.get("process") or os.path.basename(exe)),
                (self.pf_path, exe)):
            entry.delete(0, "end")
            entry.insert(0, value)
        self.pf_status.configure(
            text=f"LOADED {str(game.get('name') or '').upper()} - CHECK SETTINGS AND SAVE PROFILE")
        log_event("profile filled from detected game")

    def apply_template(self, choice):
        proc = TEMPLATES.get(choice)
        if proc:
            for e, v in ((self.pf_name, choice), (self.pf_proc, proc)):
                e.delete(0, "end")
                e.insert(0, v)

    def browse_game(self):
        path = filedialog.askopenfilename(title="Select game or shortcut")
        if path:
            self.pf_path.delete(0, "end")
            self.pf_path.insert(0, path)
            if not self.pf_proc.get().strip() and path.lower().endswith(".exe"):
                self.pf_proc.insert(0, os.path.basename(path))

    def set_profile_gpu(self, state):
        """Write or clear the Windows GPU preference for the .exe in the LAUNCH box.

        Windows keys this by executable path, so the box has to hold the game itself, not a
        shortcut and not a launcher. Turning it off also clears a launcher entry an earlier
        version wrote. The write runs on a worker and the toggle is put back where it was
        when the change cannot be confirmed.
        """
        boxed = game_path(self.pf_path.get())
        path = gpu_pref_resolve(boxed, state)
        if not path:
            self.pf_gpu.set_state(False)        # nothing to point the setting at
            note = gpu_pref_refusal(boxed)
            if state and note:
                messagebox.showinfo(APP_NAME, note)
            return
        if state and not messagebox.askyesno(
                APP_NAME, "Run this game on the high-performance GPU?\n\n" + path +
                          "\n\nThis is a Windows graphics setting. It stays set and applies "
                          "the next time the game starts."):
            self.pf_gpu.set_state(False)
            return
        self.pf_status.configure(text="CHANGING GPU SETTING...", text_color=MUTED)
        threading.Thread(target=self._gpu_pref_worker, args=(path, state), daemon=True).start()

    def _gpu_pref_worker(self, path, on):
        # the registry write belongs to this worker: safe_after() only queues UI work, and it
        # is dropped when the window is closing, so a write inside the lambda would either
        # run on the Tk thread or never happen while the switch stayed where the user put it
        ok = gpu_pref_set(path, on)
        self.safe_after(lambda: self._gpu_pref_done(ok, on))

    def _gpu_pref_done(self, ok, on):
        if not ok:
            self.pf_gpu.set_state(not on)   # the setting did not change, so neither does the switch
            self.pf_status.configure(text="COULD NOT CHANGE THE GPU PREFERENCE", text_color=ALERT)
            return
        self.pf_status.configure(
            text=("GPU HIGH PERFORMANCE - APPLIES NEXT LAUNCH" if on else
                  "GPU SETTING CLEARED - WINDOWS DECIDES"), text_color=ACCENT)

    def save_profile(self):
        name, proc = self.pf_name.get().strip(), self.pf_proc.get().strip()
        if not name or not proc:
            messagebox.showinfo(APP_NAME, "A profile needs a name and a game process name.")
            return
        path = game_path(self.pf_path.get())
        gpu = self.pf_gpu.get()
        if gpu and not gpu_pref_target(path):
            gpu = False
            self.pf_gpu.set_state(False)
            messagebox.showinfo(APP_NAME, gpu_pref_refusal(path) +
                                "\n\nThis profile was saved without the GPU preference.")
        self.profiles.append({"name": name, "process": proc, "path": path,
                              "plan": self.pf_plan.get(), "gamemode": self.pf_gm.get(),
                              "boost": self.pf_boost.get(), "gpu": gpu,
                              "auto": self.pf_auto.get(),
                              "restore": self.pf_restore.get(),
                              "close": [n for cb, names in self.pf_close.values()
                                        if cb.get() for n in names]})
        save_profiles(self.profiles)
        for e in (self.pf_name, self.pf_proc, self.pf_path):
            e.delete(0, "end")
        self.render_profiles()

    def render_profiles(self):
        for w in self.pf_list.winfo_children():
            w.destroy()
        self.pf_gpu_badge = {}
        if not self.profiles:
            ctk.CTkLabel(self.pf_list, text="NO PROFILES YET - CREATE ONE BELOW",
                         font=MONO_S, text_color=MUTED).pack(anchor="w", pady=8)
        for i, pf in enumerate(self.profiles):
            r = ctk.CTkFrame(self.pf_list, fg_color="transparent")
            r.pack(fill="x", pady=4)
            ctk.CTkLabel(r, text=pf["name"].upper(), font=MONO_B, text_color=TEXT).pack(side="left")
            ctk.CTkLabel(r, text=f"   {pf['process']}", font=MONO_S, text_color=MUTED).pack(side="left")
            if pf.get("auto"):
                ctk.CTkLabel(r, text="   AUTO", font=MONO_S, text_color=ACCENT).pack(side="left")
            if pf.get("auto") and pf.get("restore"):
                ctk.CTkLabel(r, text="   RESTORE", font=MONO_S,
                             text_color=LINE2).pack(side="left")
            if pf.get("gpu"):
                lbl = ctk.CTkLabel(r, text="   GPU ...", font=MONO_S, text_color=MUTED)
                lbl.pack(side="left")
                self.pf_gpu_badge[i] = lbl
            button(r, "DELETE", width=80, command=lambda i=i: self.delete_profile(i)).pack(side="right")
            button(r, "LAUNCH", primary=True, width=90,
                   command=lambda pf=pf: self.launch_profile(pf)).pack(side="right", padx=8)
        # the rows exist before the window's loop owns the queue, so read the values from there
        self.after(0, self.refresh_gpu_badges)
        self._publish_watch()

    def refresh_gpu_badges(self):
        """Show what Windows actually holds for each profile, read off the Tk thread.

        The saved flag only records what the profile asked for. Clearing the preference in
        Windows Settings > Display > Graphics leaves that flag behind, so a badge drawn from
        it would keep claiming HIGH after Windows stopped doing it.
        """
        if not self.pf_gpu_badge:
            return
        # exactly the rows that carry a badge, so the read cannot outlive the labels
        todo = [(i, self.profiles[i].get("path")) for i in self.pf_gpu_badge]
        self.background_scan("gpupref", lambda: [(i, gpu_pref_is_high(p)) for i, p in todo],
                             self._gpu_badges_done)

    def _gpu_badges_done(self, result):
        hits = dict(result or [])       # empty when the read failed, so nothing is claimed
        for i, lbl in self.pf_gpu_badge.items():
            high = hits.get(i)          # None = the read failed, so claim nothing
            lbl.configure(text="   " + ("GPU ?" if high is None else
                                        "GPU HIGH" if high else "GPU NOT SET"),
                          text_color=ACCENT if high else MUTED)

    def delete_profile(self, i):
        self.profiles.pop(i)
        save_profiles(self.profiles)
        self.render_profiles()

    def launch_profile(self, pf):
        if pf["close"] and not messagebox.askyesno(
                APP_NAME, "This will close:\n\n" + "\n".join(pf["close"]) + "\n\nSave your work first. Continue?"):
            return
        # a profile saved before game_path() existed can still hold a quoted path
        path = game_path(pf.get("path"))
        self.notify("MEASURING...")
        self.start_boost(pf["plan"], pf["gamemode"], pf["close"], path or None,
                         pf["process"] if pf["boost"] else None,
                         path if pf.get("gpu") else None)

    # ---- self-firing profiles
    AUTO_POLL = 4.0             # seconds between image-name polls while self-firing is armed
    AUTO_PRIORITY_TRIES = 3     # ~4 s of gaps, ~9 s with the bench: no 90 s wait on a running game

    def _armed_profiles(self):
        """The one definition of an armed profile: auto on and a process name to match."""
        return [pf for pf in getattr(self, "profiles", [])
                if pf.get("auto") and (pf.get("process") or "").strip()]

    @staticmethod
    def _watch_path(path):
        """The .exe a profile names, or "" when LAUNCH holds a shortcut or a launcher.

        Windows compares an image name to an executable, so a .lnk can never equal one.
        Using it as the discriminator matched that profile away on every poll, and AUTO
        then never fired, with nothing on screen to say why. The path stays a hint for
        everything else, just not an identity the watcher can test.
        """
        # quotes are accepted the way gpu_pref_target accepts them: a pasted "C:\...exe"
        # must keep its discriminator instead of silently losing the guard
        path = game_path(path).lower()
        return path if path.endswith(".exe") else ""

    @staticmethod
    def _generic_watch(name, want, exes_seen):
        """True when the running program cannot be told apart by its image name alone.

        With an .exe in LAUNCH, a path that did not match means the name belongs to another
        program. Without one (a shortcut or a launcher), a shared image name like javaw.exe
        is all there is: still worth applying, never worth claiming as confirmed.
        """
        if want:
            return not exes_seen
        return name in GENERIC_NAMES

    def _publish_watch(self):
        """Hand the watcher a plain snapshot: it must never read self.profiles off-thread."""
        watch = [(pf["process"].strip().lower(), self._watch_path(pf.get("path")))
                 for pf in self._armed_profiles()]
        names = {name for name, _path in watch}
        # an auto-applied profile must keep being watched until its game exits, even if
        # the profile is edited or deleted while the game is still running
        for session in getattr(self, "_auto_sessions", []):
            name = session.get("process") or ""
            if name and name not in names:
                watch.append((name, session.get("path") or ""))
                names.add(name)
        self._watch = tuple(watch)

    def set_watch(self, on):
        self.settings["profiles"] = {**self.settings.get("profiles", {}), "watch": bool(on)}
        try:
            save_settings(self.settings)
        except Exception:
            pass                # the switch still works for this session, it just will not stick

    def watch_games(self):
        """One daemon thread for the session: poll image names, decide back on the Tk thread."""
        while not self._closing:
            time.sleep(self.AUTO_POLL)
            watch = self._watch
            if not watch:
                continue
            try:
                seen, exes = self._poll_names({n for n, _p in watch}, {n for n, p in watch if p})
            except Exception:
                continue    # one psutil error must not end auto mode for the rest of the session
            if not self.safe_after(lambda: self._watch_poll(seen, exes)):
                return      # window gone: nothing left to fire, and nothing to undo

    @staticmethod
    def _poll_names(wanted, need_exe):
        """Image names only on the hot path; an exe is read only for names that matched."""
        seen, exes = set(), {}
        for p in psutil.process_iter(["name"]):
            name = (p.info.get("name") or "").lower()
            if name not in wanted:
                continue
            seen.add(name)
            if name in need_exe:
                try:
                    exe = (psutil.Process(p.pid).exe() or "").lower()
                except psutil.Error:
                    continue    # protected process: its image name has to do
                exes.setdefault(name, set()).add(exe)
        return seen, exes

    def _watch_sessions_running(self, sessions, seen, exes):
        """Remove auto-fired sessions whose game exited; return their profile names."""
        if not sessions:
            return []
        exited, keep = [], []
        for session in list(sessions):
            name = session.get("process") or ""
            want = session.get("path") or ""
            exes_seen = exes.get(name) or set()
            running = bool(name and name in seen and not (
                want and exes_seen and want not in exes_seen))
            (keep if running else exited).append(session)
        if exited:
            sessions[:] = keep
        return [s.get("name") or s.get("process") or "game" for s in exited]

    def _watch_schedule_restore(self, exited):
        """Restore once after the last auto game exits, waiting out a live boost."""
        label = ", ".join(dict.fromkeys(str(n).upper() for n in exited if n)) or "GAME"
        if getattr(self, "_boost_active", 0):
            self._auto_restore_pending = True
            self._auto_restore_label = label
            return
        self._watch_restore_exited(label)

    def _watch_restore_exited(self, label="GAME"):
        self._auto_restore_pending = False
        self._auto_restore_label = ""
        if getattr(self, "_auto_sessions", None):
            return
        if self.prev_plan or self._gm_saved:
            self.notify(f"{label} EXITED - RESTORING PROFILE")
            log_event("auto restore requested")
            self.restore()

    def _watch_poll(self, seen, exes):
        """Apply at most one profile per poll, from a name seen in two consecutive polls."""
        # image name -> the .exe to check against, "" when unknown. An .exe from any
        # profile wins over an empty hint from a shortcut on the same name, so one profile's
        # shortcut cannot remove another profile's guard.
        paths = {}
        for seen_name, seen_path in self._watch:
            paths[seen_name] = paths.get(seen_name) or seen_path
        sessions = getattr(self, "_auto_sessions", None)
        if sessions:
            exited = self._watch_sessions_running(sessions, seen, exes)
            if exited:
                self._publish_watch()
                if not sessions:
                    self._watch_schedule_restore(exited)
        if not (self._watch and self.watch_on.get() and self.access != "expired"):
            self._auto_seen, self._auto_primed = {}, False
            return
        matched = set()
        for name in paths.keys() & seen:
            want, exes_seen = paths[name], exes.get(name) or set()
            if want and exes_seen and want not in exes_seen:
                continue        # same image name, another program: javaw.exe is every Java tool
            matched.add(name)
        if not self._auto_primed:
            # whatever is already running when SpaceFlex starts is the baseline, not a launch: it
            # starts at two sightings, so it can never reach the count that fires a profile
            self._auto_seen, self._auto_primed = dict.fromkeys(matched, 2), True
            return
        if self._boost_active:
            # a boost or restore is still applying its own tweaks; firing now would bump
            # _boost_gen and cut it short. Counts do not advance, but a game that has exited
            # leaves, so a sighting cannot straddle the pause and arrive half-counted.
            self._auto_seen = {n: c for n, c in self._auto_seen.items() if n in matched}
            return
        self._auto_seen = {name: self._auto_seen.get(name, 0) + 1 for name in matched}
        ready = sorted(name for name, count in self._auto_seen.items() if count == 2)
        if not ready:
            return
        name = ready[0]                             # one per poll: two boosts would supersede
        for other in ready[1:]:
            self._auto_seen[other] = 0              # staggered onto a later poll, not dropped
        armed = [pf for pf in self._armed_profiles()
                 if pf["process"].strip().lower() == name]
        if not armed:
            return
        # two profiles can watch one image name: apply the one whose own .exe matched,
        # not whichever happens to sit first in the list
        want = paths[name]
        pf = next((c for c in armed if want and self._watch_path(c.get("path")) == want), armed[0])
        self.auto_activate(pf, generic_name=self._generic_watch(name, want, exes.get(name)))

    def auto_activate(self, pf, generic_name=False):
        """Apply a profile because its game started - nothing a game start cannot justify.

        close is [] and launch is None on purpose: _boost() runs close_processes() and
        os.startfile(), and a game that crashes on start would then be relaunched forever
        and close other apps with nobody having clicked anything. start_boost() sees this
        exactly like a manual ACTIVATE, so the journal records the first was and the undo
        offer still works.
        """
        note = "  (GENERIC NAME - CONFIRM THE GAME PATH)" if generic_name else ""
        self.notify(f"{pf['name'].upper()} STARTED - APPLYING PROFILE{note}")
        sessions = getattr(self, "_auto_sessions", None)
        if (sessions is not None and pf.get("restore")
                and (pf.get("plan") or pf.get("gamemode"))):
            proc = (pf.get("process") or "").strip().lower()
            sessions.append({"name": pf.get("name") or proc, "process": proc,
                             "path": self._watch_path(pf.get("path"))})
            self._publish_watch()
        self.start_boost(pf.get("plan", False), pf.get("gamemode", False), [], None,
                         pf["process"] if pf.get("boost") else None,
                         pf.get("path") if pf.get("gpu") else None,
                         tries=self.AUTO_PRIORITY_TRIES)

    # ---- network
    def pg_network(self, fr):
        self.head(fr, "NETWORK", "CLEAR STALE DNS AND CHECK YOUR CONNECTION QUALITY")
        p = self.panel(fr, "DNS cache")
        r = ctk.CTkFrame(p, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(0, 12))
        button(r, "FLUSH DNS", primary=True, width=140, command=self.do_flush).pack(side="left")
        self.dns_status = ctk.CTkLabel(r, text="CLEARS CACHED LOOKUPS - FIXES STALE OR BROKEN ADDRESSES",
                                       font=MONO_S, text_color=MUTED)
        self.dns_status.pack(side="left", padx=12)

        p = self.panel(fr, "Ping test")
        r = ctk.CTkFrame(p, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(0, 10))
        self.ping_host = field(r, "extra host to test, e.g. a game server (optional)")
        self.ping_host.pack(side="left", fill="x", expand=True)
        self.ping_btn = button(r, "RUN TEST", primary=True, width=120, command=self.run_ping)
        self.ping_btn.pack(side="left", padx=(10, 0))
        self.ping_grid = ctk.CTkFrame(p, fg_color="transparent")
        self.ping_grid.pack(fill="x", padx=14, pady=(0, 6))
        self.ping_sum = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED)
        self.ping_sum.pack(anchor="w", padx=14, pady=(0, 12))
        self.draw_ping([])

    def do_flush(self):
        self.dns_status.configure(text="FLUSHING...", text_color=MUTED)

        def work():
            try:
                ok = subprocess.run(["ipconfig", "/flushdns"], capture_output=True, text=True,
                                    creationflags=NOWIN).returncode == 0
            except Exception:
                ok = False
            msg = "DNS CACHE CLEARED" if ok else "FAILED - RUN AS ADMINISTRATOR"
            self.safe_after(lambda: self.dns_status.configure(text=msg, text_color=ACCENT if ok else ALERT))
        threading.Thread(target=work, daemon=True).start()

    def run_ping(self):
        targets = list(PING_TARGETS)
        extra = self.ping_host.get().strip()
        if extra:
            host, _, port = extra.partition(":")
            targets.append((host[:14].upper(), host, int(port) if port.isdigit() else 443))
        self.ping_btn.configure(state="disabled")
        self.ping_sum.configure(text="TESTING... ABOUT 5 SECONDS", text_color=MUTED)
        threading.Thread(target=self._ping_worker, args=(targets,), daemon=True).start()

    def _ping_worker(self, targets):
        with ThreadPoolExecutor(max_workers=len(targets)) as ex:
            stats = list(ex.map(lambda t: tcp_ping(t[1], t[2]), targets))
        self.safe_after(lambda: self.draw_ping([(t[0], st) for t, st in zip(targets, stats)]))

    def draw_ping(self, results):
        for w in self.ping_grid.winfo_children():
            w.destroy()
        widths = (120, 70, 70, 70, 70, 60, 100)
        for c, (h, w) in enumerate(zip(("TARGET", "AVG", "MIN", "MAX", "JITTER", "LOSS", "RATING"), widths)):
            ctk.CTkLabel(self.ping_grid, text=h, font=DATA_S, text_color=MUTED, width=w,
                         anchor="w" if c in (0, 6) else "e").grid(row=0, column=c, pady=(0, 4))
        best = None
        for r, (label, st) in enumerate(results, 1):
            if st["avg"] is None:
                vals, rating, color = ["--", "--", "--", "--"], "OFFLINE", ALERT
            else:
                a = st["avg"]
                vals = [f"{a:.0f} ms", f"{st['min']:.0f} ms", f"{st['max']:.0f} ms", f"{st['jitter']:.0f} ms"]
                rating, color = (("EXCELLENT", ACCENT) if a < 30 else ("GOOD", ACCENT) if a < 60 else
                                 ("FAIR", MUTED) if a < 100 else ("POOR", ALERT))
                if best is None or a < best[1]:
                    best = (label, a)
            cells = [label] + vals + [f"{st['loss']:.0f}%", rating]
            for c, (txt, w) in enumerate(zip(cells, widths)):
                ctk.CTkLabel(self.ping_grid, text=txt, font=DATA, width=w,
                             text_color=color if c == 6 else TEXT,
                             anchor="w" if c in (0, 6) else "e").grid(row=r, column=c, pady=2)
        if results:
            self.ping_sum.configure(
                text=(f"BEST ROUTE: {best[0]} AT {best[1]:.0f} ms" if best else
                      "NO RESPONSE - CHECK YOUR CONNECTION OR FIREWALL"), text_color=TEXT)
        self.ping_btn.configure(state="normal")

    # ---- display tuning
    def pg_display(self, fr):
        self.head(fr, "DISPLAY", "LIVE SCREEN COLOR GRADING - WORKS ON ANY GRAPHICS CARD")

        p = self.panel(fr, "Preview")
        self.base, self.preview_source = load_base_scene(PW, PH)
        self.pv = tk.Canvas(p, width=PW, height=PH, bg=PANEL, highlightthickness=0,
                            cursor="sb_h_double_arrow")
        self.pv.pack(padx=14, pady=(0, 4))
        self.pv_img = self.pv.create_image(0, 0, anchor="nw")
        self.pv_line = self.pv.create_line(0, 0, 0, PH, fill=TEXT, width=2)
        self.pv_handle = self.pv.create_oval(0, 0, 0, 0, fill=BG, outline=TEXT, width=2)
        self.pv_arrows = self.pv.create_text(0, 0, text="<>", fill=TEXT, font=MONO_S)
        self.pv.create_rectangle(10, 10, 76, 30, fill=BG, outline=BORDER)
        self.pv.create_text(43, 20, text="BEFORE", fill=TEXT, font=MONO_S)
        self.pv.create_rectangle(PW - 76, 10, PW - 10, 30, fill=ACCENT, outline=ACCENT)
        self.pv.create_text(PW - 43, 20, text="AFTER", fill=INK, font=MONO_S)
        self.split = 0.5
        self.pv.bind("<Button-1>", self.drag_split)
        self.pv.bind("<B1-Motion>", self.drag_split)
        foot = ctk.CTkFrame(p, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(4, 12))
        ctk.CTkLabel(foot, text="DRAG TO COMPARE BEFORE AND AFTER", font=MONO_S,
                     text_color=MUTED).pack(side="left")
        if self.preview_source == "user":
            src_text = "USING YOUR OWN PREVIEW IMAGE"
        elif self.preview_source == "bundled":
            src_text = f"{PREVIEW_CREDIT} - CLICK FOR CREDIT | YOUR OWN: preview.jpg"
        else:
            src_text = f"DROP preview.jpg NEXT TO {APP_NAME.upper()} TO USE YOUR OWN"
        src_lbl = ctk.CTkLabel(foot, text=src_text, font=MONO_S, text_color=MUTED)
        src_lbl.pack(side="right")
        if self.preview_source == "bundled":
            src_lbl.configure(cursor="hand2")
            src_lbl.bind("<Button-1>", lambda e: messagebox.showinfo(
                "PREVIEW IMAGE CREDIT", preview_credit_text()))
            src_lbl.bind("<Enter>", lambda e: src_lbl.configure(text_color=TEXT))
            src_lbl.bind("<Leave>", lambda e: src_lbl.configure(text_color=MUTED))

        p = self.panel(fr, "Presets")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 12))
        self.thumbs = []
        small = self.base.resize((108, 62))
        for name, vals in DISPLAY_PRESETS.items():
            m, off = color_matrix({**DISPLAY_DEFAULTS, **vals})
            ph = ImageTk.PhotoImage(process(small, m, off))
            self.thumbs.append(ph)
            cell = ctk.CTkFrame(row, fg_color="transparent")
            cell.pack(side="left", padx=(0, 10))
            im = tk.Label(cell, image=ph, bd=1, bg=PANEL, highlightthickness=1,
                          highlightbackground=BORDER, cursor="hand2")
            im.pack()
            lb = ctk.CTkLabel(cell, text=name.upper(), font=MONO_S, text_color=MUTED)
            lb.pack(pady=(3, 0))
            for w in (im, lb):
                w.bind("<Button-1>", lambda e, v=vals: self.apply_preset(v))

        p = self.panel(fr, "Controls")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 6))
        d = self.settings.get("display", {})
        self.display_on = Toggle(row, on=bool(d.get("apply", True)))
        self.display_on.pack(side="left")
        ctk.CTkLabel(row, text="APPLY TO SCREEN", font=MONO, text_color=TEXT).pack(
            side="left", padx=(10, 24))
        self.autostart = Toggle(row, on=self._autostart_state)
        self.autostart.pack(side="left")
        self._start_toggles.append(self.autostart)
        ctk.CTkLabel(row, text="START WITH WINDOWS", font=MONO, text_color=TEXT).pack(
            side="left", padx=(10, 0))
        row2 = ctk.CTkFrame(p, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(2, 6))
        button(row2, "RESET TO NEUTRAL", width=170, command=self.reset_display).pack(side="left")
        button(row2, "RETRY SCREEN EFFECT", width=170, command=self.retry_effect).pack(
            side="left", padx=(8, 0))
        self.fx_note = ctk.CTkLabel(p, text="", font=MONO_S, text_color=ALERT,
                                    wraplength=600, justify="left")
        self.fx_note.pack(anchor="w", padx=14, pady=(0, 2))
        ctk.CTkLabel(p, text=f"KEEP {APP_NAME.upper()} OPEN OR MINIMIZED - COLORS RESET "
                             "WHEN IT CLOSES",
                     font=MONO_S, text_color=MUTED).pack(anchor="w", padx=14, pady=(0, 12))
        self.display_on.on_flip = lambda st: self.refresh_display()
        self.autostart.on_flip = self.set_autostart

        p = self.panel(fr, "Adjust")
        self.tab = ctk.CTkSegmentedButton(p, values=["COLOR", "TONE"], command=self.switch_tab,
                                          corner_radius=RADIUS_S, font=MONO_S, selected_color=EMBER_DIM,
                                          selected_hover_color=EMBER_DIM, unselected_color=EMPTY,
                                          unselected_hover_color=BORDER, text_color=TEXT)
        self.tab.pack(fill="x", padx=14, pady=(0, 2))
        self.tab.set("COLOR")
        ctk.CTkLabel(p, text="DOUBLE-CLICK A SLIDER TO RESET IT", font=MONO_S,
                     text_color=MUTED).pack(anchor="w", padx=14, pady=(2, 8))
        self.dsl = {}
        self.tab_color = ctk.CTkFrame(p, fg_color="transparent")
        self.tab_color.grid_columnconfigure((0, 1), weight=1)
        self.tab_tone = ctk.CTkFrame(p, fg_color="transparent")
        self.tab_tone.grid_columnconfigure((0, 1), weight=1)
        for i, (key, label, lo, hi) in enumerate(SLIDERS_COLOR):
            self.build_slider(self.tab_color, key, label, lo, hi).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=10, pady=6)
        for i, (key, label, lo, hi) in enumerate(SLIDERS_TONE):
            self.build_slider(self.tab_tone, key, label, lo, hi).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=10, pady=6)
        self.tab_color.pack(fill="x", padx=4, pady=(0, 14))

    def build_slider(self, parent, key, label, lo, hi):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        top = ctk.CTkFrame(row, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=label, font=MONO_S, text_color=MUTED).pack(side="left")
        val = ctk.CTkLabel(top, text=fmt_dv(key, self.dv[key]), font=MONO_S, text_color=ACCENT)
        val.pack(side="right")
        sl = ctk.CTkSlider(row, from_=lo, to=hi, height=14, corner_radius=7,
                           button_corner_radius=7, button_length=12, fg_color=EMPTY,
                           progress_color=ACCENT, button_color=TEXT, button_hover_color=ACCENT,
                           command=lambda v, k=key: self.on_slider(k, v))
        sl.pack(fill="x", pady=(3, 0))
        sl.set(self.dv[key])
        sl.bind("<Double-Button-1>", lambda e, k=key: self.reset_slider(k), add="+")
        self.dsl[key] = (sl, val)
        return row

    def switch_tab(self, name):
        for f in (self.tab_color, self.tab_tone):
            f.pack_forget()
        (self.tab_color if name == "COLOR" else self.tab_tone).pack(fill="x", padx=4, pady=(0, 14))

    def retry_effect(self):
        if self.effect.retry():
            self.refresh_display()
        else:
            self.fx_note.configure(
                text="STILL COULD NOT APPLY - THIS IS COMMON OVER REMOTE DESKTOP, IN A VIRTUAL "
                     "MACHINE, OR WHILE THE SESSION IS LOCKED")

    def set_slider(self, key, v):
        sl, lbl = self.dsl[key]
        sl.set(v)
        self.dv[key] = v
        lbl.configure(text=fmt_dv(key, v))

    def on_slider(self, key, v):
        self.set_slider(key, round(v))
        self.schedule_display()

    def reset_slider(self, key):
        self.set_slider(key, DISPLAY_DEFAULTS[key])
        self.schedule_display()

    def reset_display(self):
        self.apply_preset({})

    def apply_preset(self, vals):
        for k, v in DISPLAY_DEFAULTS.items():
            self.set_slider(k, vals.get(k, v))
        self.refresh_display()

    def schedule_display(self):
        if self._dj:
            self.after_cancel(self._dj)
        self._dj = self.after(40, self.refresh_display)

    def refresh_display(self, save=True):
        self._dj = None
        m, off = color_matrix(self.dv)
        self.after_img = process(self.base, m, off)
        self.compose()
        ok = self.effect.set(m, off) if self.display_on.get() else self.effect.set(*IDENTITY)
        self.fx_note.configure(text="" if ok or not self.display_on.get() else
                               "COULD NOT APPLY TO SCREEN YET - PRESS RETRY SCREEN EFFECT BELOW")
        if save:
            if self._sj:
                self.after_cancel(self._sj)
            self._sj = self.after(600, self.save_display)

    def compose(self):
        w, h = self.base.size
        x = int(w * self.split)
        out = self.after_img.copy()
        if x > 0:
            out.paste(self.base.crop((0, 0, x, h)), (0, 0))
        self.pv_photo = ImageTk.PhotoImage(out)
        self.pv.itemconfig(self.pv_img, image=self.pv_photo)
        self.pv.coords(self.pv_line, x, 0, x, h)
        self.pv.coords(self.pv_handle, x - 13, h // 2 - 13, x + 13, h // 2 + 13)
        self.pv.coords(self.pv_arrows, x, h // 2)

    def drag_split(self, e):
        self.split = min(max(e.x / PW, 0.02), 0.98)
        if self.after_img is not None:
            self.compose()

    def save_display(self):
        self._sj = None
        self.settings["display"] = {"values": self.dv, "apply": self.display_on.get(),
                                    "autostart": bool(self._autostart_state)}
        try:
            save_settings(self.settings)
        except OSError:
            pass

    # ---- background mode: start with Windows and close to tray
    def _bg_cfg(self):
        bg = self.settings.get("background")
        return dict(bg) if isinstance(bg, dict) else {}

    def tray_enabled(self):
        """Tray mode inherits PROFILES: it needs a non-expired licence."""
        return self.access != "expired" and bool(self._bg_cfg().get("tray"))

    def _sync_start_toggles(self):
        for t in getattr(self, "_start_toggles", []):
            try:
                t.set_state(self._autostart_state)
            except Exception:
                pass

    def refresh_autostart(self):
        """Read HKCU Run off the Tk thread so the toggles show Windows' real state."""
        self.background_scan("autostart", autostart_enabled, self._autostart_loaded)

    def _autostart_loaded(self, found):
        if found is None:
            return
        self._autostart_state = bool(found)
        self._sync_start_toggles()

    def set_autostart(self, state):
        if getattr(self, "_autostart_busy", False):
            self._sync_start_toggles()
            return
        self._autostart_busy = True
        want = bool(state)

        def done(ok):
            self._autostart_busy = False
            if ok:
                self._autostart_state = want
                self._sync_start_toggles()
                self.save_display()
            else:
                self._sync_start_toggles()
                messagebox.showerror(APP_NAME, "Could not change the Windows startup entry.")

        # same kind as the startup read, so a slow read cannot overwrite this write
        self.background_scan("autostart", lambda: write_autostart(want), done)

    def _sync_tray_toggle(self):
        if not hasattr(self, "tray_toggle"):
            return
        allowed = self.access != "expired"
        try:
            self.tray_toggle.configure(state="normal" if allowed else "disabled")
            self.tray_toggle.set_state(allowed and bool(self._bg_cfg().get("tray"))
                                       and self._tray is not None)
        except Exception:
            pass

    def _update_tray_note(self):
        if not hasattr(self, "tray_note"):
            return
        if self.access == "expired":
            text, color = "TRAY MODE IS PART OF PROFILES - NEEDS A FULL LICENSE", MUTED
        elif self._tray is not None:
            text = "CLOSING THE WINDOW HIDES IT TO THE TRAY. QUIT FROM THE TRAY MENU."
            color = ACCENT
        else:
            text = "OFF: CLOSING EXITS. ON: CLOSING HIDES TO THE TRAY - QUIT FROM ITS MENU."
            color = MUTED
        try:
            self.tray_note.configure(text=text, text_color=color)
        except Exception:
            pass

    def set_tray(self, state):
        if self.access == "expired":
            self._sync_tray_toggle()
            self._update_tray_note()
            return
        want = bool(state)
        if want and not self.start_tray():
            self._sync_tray_toggle()
            if hasattr(self, "tray_note"):
                self.tray_note.configure(text="SYSTEM TRAY UNAVAILABLE - CLOSING WILL EXIT",
                                         text_color=ALERT)
            return
        bg = self._bg_cfg()
        bg["tray"] = want
        self.settings["background"] = bg
        try:
            save_settings(self.settings)
        except Exception:
            pass
        if not want:
            self.stop_tray()
        self._sync_tray_toggle()
        self._update_tray_note()

    def start_tray(self):
        if self._tray is not None:
            return True
        if os.name != "nt":
            return False
        try:
            self._tray = TrayIcon(APP_NAME, self.tray_open, self.tray_undo, self.tray_quit)
        except Exception:
            log_event("tray unavailable")
            self._tray = None
            return False
        return True

    def _poll_tray(self):
        """Drain tray actions on the Tk thread. WNDPROC only queues them."""
        if self._closing:
            return
        tray = self._tray
        if tray is not None:
            try:
                tray.drain_actions()
            except Exception:
                log_event("tray action failed")
        if not self._closing:
            self.after(100, self._poll_tray)

    def stop_tray(self):
        tray, self._tray = self._tray, None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass

    def hide_to_tray(self):
        try:
            log_event("hidden to tray")
            self.withdraw()
        except tk.TclError:
            pass

    def tray_open(self):
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.attributes("-topmost", True)
            self.after(150, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except tk.TclError:
            pass

    def tray_undo(self):
        if self.prev_plan or self._gm_saved:
            log_event("tray undo")
            self.restore()
        elif getattr(self, "undo_entry", None):
            log_event("tray undo")
            self.undo_last_session()
        else:
            self.notify("NOTHING TO UNDO")

    def tray_quit(self):
        log_event("tray quit")
        self.quit_app()

    def _start_minimized(self):
        if self._tray is not None:
            self.hide_to_tray()
        else:
            self.iconify()

    def quit_app(self):
        self._quitting = True
        self._exit_app()

    def _exit_app(self):
        if self._closing:
            return
        log_event("exit")
        self._closing = True
        self.save_display()
        self.stop_tray()
        self.effect.shutdown()
        self.destroy()

    def report_callback_exception(self, exc, val, tb):
        # Tk catches callback errors itself; without this they only reach a console a
        # windowed build does not have
        log_exception("CRASH in UI callback", exc, val, tb)
        try:
            super().report_callback_exception(exc, val, tb)   # source runs keep the traceback
        except Exception:
            pass

    def copy_diagnostics(self):
        """Copy the redacted report to the clipboard. Clipboard only - nothing is sent."""
        text = diagnostics_text(self._gpu_label)
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except tk.TclError:
            self._flash_diag("CLIPBOARD UNAVAILABLE", ALERT)
            return
        log_event("diagnostics copied")
        self._flash_diag("COPIED TO CLIPBOARD", ACCENT)

    def _flash_diag(self, text, color):
        """Show a temporary label on the link, then put it back even after a failure."""
        self.diag_lbl.configure(text=text, text_color=color)
        if self._diag_after:
            try:
                self.after_cancel(self._diag_after)
            except tk.TclError:
                pass
        self._diag_after = self.after(5000, self._reset_diag_label)

    def _reset_diag_label(self):
        self._diag_after = None
        self.diag_lbl.configure(text="COPY DIAGNOSTICS", text_color=MUTED)

    def on_close(self):
        if not self._quitting and self.tray_enabled() and self.start_tray():
            self.hide_to_tray()
            return
        self._exit_app()

    # ---- licensing
    def compute_access(self):
        if not license_enabled():
            return "dev"
        key = str(self.lic.get("key") or "")
        test_blocked = key.upper().startswith("TEST-") and not devtools_enabled()
        if key and license_trusted(self.lic, max(time.time(), self.trial_seen)) and not test_blocked:
            return "licensed"
        return "trial" if self.trial_days_left() > 0 else "expired"

    def trial_days_left(self):
        # the anchors are written once at launch, so no registry work happens on this path
        now = max(int(time.time()), self.trial_seen)    # a wound-back clock adds no days
        used = max(0.0, (now - self.trial_start) / 86400)
        return max(0, int(math.ceil(LICENSE_CONFIG["trial_days"] - used)))

    def access_label(self):
        return {"dev": "DEV BUILD", "licensed": "LICENSED",
                "trial": f"TRIAL {self.trial_days_left()}D", "expired": "UNLICENSED"}[self.access]

    def refresh_nav_locks(self):
        for name, (b, _strip) in self.nav.items():
            tag = "   LOCKED" if name in PREMIUM_PAGES and self.access == "expired" else ""
            b.configure(text=f"{PAGE_META[name]['no']:02d}   {name}{tag}")

    def refresh_access(self):
        self.access = self.compute_access()
        self.refresh_nav_locks()
        if hasattr(self, "access_lbl"):
            self.access_lbl.configure(text=f"V{APP_VERSION}   ·   {self.access_label()}")
        if hasattr(self, "lic_badge"):
            self.render_license()
        if hasattr(self, "tray_toggle"):
            if self.access == "expired":
                self.stop_tray()
            elif self.tray_enabled() and self._tray is None:
                self.start_tray()
            self._sync_tray_toggle()
            self._update_tray_note()

    def pg_license(self, fr):
        self.head(fr, "LICENSE", "ONE KEY - ACTIVATE ONCE AND IT STAYS ACTIVATED")
        p = self.panel(fr, "Status")
        self.lic_badge = ctk.CTkLabel(p, text="", font=DISPLAY, text_color=TEXT)
        self.lic_badge.pack(anchor="w", padx=14)
        self.lic_desc = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED,
                                     wraplength=640, justify="left")
        self.lic_desc.pack(anchor="w", padx=14, pady=(2, 8))
        self.lic_notice = ctk.CTkLabel(p, text="", font=MONO_S, text_color=ALERT,
                                       wraplength=640, justify="left")
        self.lic_notice.pack(anchor="w", padx=14, pady=(0, 6))
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkLabel(row, text=f"VERSION {APP_VERSION}", font=MONO, text_color=TEXT).pack(side="left")
        button(row, "CHECK FOR UPDATES", width=180,
               command=lambda: self.check_updates(manual=True)).pack(side="left", padx=12)
        row2 = ctk.CTkFrame(p, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(0, 4))
        self.upd_auto = Toggle(row2, on=self.auto_update())
        self.upd_auto.pack(side="left")
        self.upd_auto.on_flip = self.set_auto_update
        ctk.CTkLabel(row2, text="INSTALL UPDATES ON LAUNCH WITHOUT ASKING", font=MONO,
                     text_color=TEXT).pack(side="left", padx=(10, 0))
        ctk.CTkLabel(p, text=f"ON: A NEW BUILD DOWNLOADS AND REPLACES {APP_NAME.upper()} "
                             "BY ITSELF, THEN REOPENS.\n"
                             "OFF: THE BOTTOM BAR SHOWS THE UPDATE AND WAITS FOR A CLICK.",
                     font=MONO_S, text_color=MUTED, wraplength=640, justify="left").pack(
            anchor="w", padx=14, pady=(0, 10))

        p = self.panel(fr, "Activation")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.lic_entry = field(row, "paste your license key")
        self.lic_entry.pack(side="left", fill="x", expand=True)
        self.lic_btn = button(row, "ACTIVATE", primary=True, width=120,
                              command=self.activate_license)
        self.lic_btn.pack(side="left", padx=(10, 0))
        row2 = ctk.CTkFrame(p, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(0, 8))
        button(row2, "BUY A LICENSE", width=150, command=self.open_store).pack(side="left")
        button(row2, "REMOVE KEY", width=120, command=self.remove_license).pack(side="left", padx=8)
        self.lic_status = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED,
                                       wraplength=640, justify="left")
        self.lic_status.pack(anchor="w", padx=14, pady=(0, 12))

        p = self.panel(fr, "How it works")
        for line in ("ENTER THE KEY FROM YOUR PURCHASE EMAIL - THE APP CHECKS IT ONCE, THEN REMEMBERS IT.",
                     "NO ACCOUNT NEEDED. THE CHECK IS A SINGLE HTTPS REQUEST.",
                     "WORKS OFFLINE AFTER ACTIVATION - IT ONLY RECHECKS EVERY FEW DAYS.",
                     "REFUNDED OR CHARGED-BACK KEYS STOP WORKING AUTOMATICALLY."):
            ctk.CTkLabel(p, text=line, font=MONO_S, text_color=MUTED, wraplength=640,
                         justify="left").pack(anchor="w", padx=14, pady=2)
        ctk.CTkLabel(p, text="").pack(pady=4)

        if self.lic.get("key"):
            self.lic_entry.insert(0, self.lic["key"])
        self.render_license()

    def render_license(self):
        state = self.access
        if state == "dev":
            badge, color = "DEVELOPER BUILD", ACCENT
            desc = ("LICENSING IS NOT CONFIGURED IN THIS BUILD. SET product_id OR "
                    "product_permalink IN LICENSE_CONFIG AT THE TOP OF spaceflex.py BEFORE SELLING.")
        elif state == "licensed":
            badge, color = "LICENSED", ACCENT
            desc = "THANK YOU - THIS PC IS ACTIVATED."
            if self.lic.get("email"):
                desc += f"   PURCHASE: {self.lic['email']}"
            desc += "   RECHECKED AUTOMATICALLY."
            if self.lic.get("_legacy"):
                desc += "   ONE ONLINE CHECK KEEPS IT ACTIVE."
        elif state == "trial":
            badge, color = "TRIAL", TEXT
            desc = (f"{self.trial_days_left()} DAYS LEFT IN YOUR FREE TRIAL. "
                    "EVERY PAGE IS UNLOCKED UNTIL IT ENDS.")
            if self.lic.get("key") and self.lic.get("_legacy"):
                desc += "   CONNECT ONCE TO VERIFY THIS LICENSE."
        else:
            badge, color = "TRIAL ENDED", ALERT
            desc = ("THE FREE TRIAL HAS ENDED. OVERVIEW, NETWORK, CLEANER AND STARTUP STAY FREE - "
                    "GAME MODE, PROFILES, DISPLAY AND DISK NEED A KEY.")
            if self.lic.get("key") and self.lic.get("_legacy"):
                desc = ("THIS LICENSE NEEDS ONE ONLINE CHECK. CONNECT TO THE INTERNET AND "
                        f"REOPEN {APP_NAME.upper()}, OR RE-ENTER YOUR KEY.")
        self.lic_badge.configure(text=badge, text_color=color)
        self.lic_desc.configure(text=desc)

    def activate_license(self):
        if not license_enabled():
            self.lic_status.configure(text="LICENSING IS NOT CONFIGURED IN THIS BUILD",
                                      text_color=ALERT)
            return
        key = self.lic_entry.get().strip()
        if not key:
            self.lic_status.configure(text="PASTE YOUR KEY FIRST", text_color=ALERT)
            return
        self.lic_btn.configure(state="disabled")
        self.lic_status.configure(text="CHECKING KEY...", text_color=MUTED)
        threading.Thread(target=self._lic_worker, args=(key,), daemon=True).start()

    def _lic_worker(self, key):
        ok, msg, email = verify_license(key)
        self.safe_after(lambda: self._lic_done(key, ok, msg, email))

    def _lic_done(self, key, ok, msg, email):
        self.lic_btn.configure(state="normal")
        if ok is None:
            self.lic_status.configure(text=msg, text_color=ALERT)
            return
        if ok:
            remember_secret(key, email)      # before any later breadcrumb can quote them
            log_event("license activated")
            self.lic = {"key": key, "valid": True, "validated_at": int(time.time()),
                        "email": email}
            save_license(self.lic)
            _mark_license_signed(self.lic)
            self.lic_status.configure(text="ACTIVATED" + (f" - {email}" if email else ""),
                                      text_color=ACCENT)
            self.lic_notice.configure(text="")
        else:
            log_event("license rejected")
            if self.lic.get("key") == key:
                self.lic = {}
                clear_license()
            self.lic_status.configure(text=msg, text_color=ALERT)
        self.refresh_access()

    def remove_license(self):
        if not self.lic:
            return
        if not messagebox.askyesno(APP_NAME, "Remove the license key from this PC?"):
            return
        self.lic = {}
        clear_license()
        self.lic_entry.delete(0, "end")
        self.lic_status.configure(text="KEY REMOVED", text_color=MUTED)
        self.lic_notice.configure(text="")
        self.refresh_access()

    def open_store(self):
        if LICENSE_CONFIG["store_url"]:
            webbrowser.open(LICENSE_CONFIG["store_url"])
        else:
            messagebox.showinfo(APP_NAME, "Set store_url in LICENSE_CONFIG to your store page.")

    # ---- dev tools (only reachable with --dev or dev_tools=True)
    def pg_dev(self, fr):
        self.head(fr, "DEV TOOLS", "LICENSE OPERATIONS - DEV ONLY. NEVER SHIP A BUILD WITH THIS PAGE.")
        d = load_dev()

        p = self.panel(fr, "Gumroad connection")
        ctk.CTkLabel(p, text="ACCESS TOKEN: gumroad.com > SETTINGS > ADVANCED > APPLICATIONS > "
                            "CREATE TOKEN WITH THE view_sales SCOPE",
                     font=MONO_S, text_color=MUTED, wraplength=680, justify="left").pack(
            anchor="w", padx=14, pady=(0, 6))
        self.dev_token = field(p, "paste your Gumroad access token")
        self.dev_token.configure(show="*")
        if d.get("token"):
            self.dev_token.insert(0, d["token"])
        self.dev_token.pack(fill="x", padx=14, pady=(0, 6))
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 6))
        self.dev_pid = field(row, "product_id (blank = all products)")
        pid = str(d.get("product_id") or LICENSE_CONFIG["product_id"])
        if pid:
            self.dev_pid.insert(0, pid)
        self.dev_pid.pack(side="left", fill="x", expand=True)
        self.dev_load_btn = button(row, "LOAD SALES", primary=True, width=130,
                                   command=self.dev_load_sales)
        self.dev_load_btn.pack(side="left", padx=(8, 0))
        button(row, "OPEN GUMROAD", width=150, command=self.dev_open_gumroad).pack(side="left", padx=(8, 0))
        self.dev_sum = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED)
        self.dev_sum.pack(anchor="w", padx=14, pady=(0, 10))

        p = self.panel(fr, "Sales and license keys")
        self.dev_list = ctk.CTkScrollableFrame(p, height=190, fg_color="transparent", corner_radius=0)
        self.dev_list.pack(fill="x", padx=6, pady=(0, 10))
        ctk.CTkLabel(self.dev_list, text="LOAD YOUR SALES TO SEE EVERY KEY AND ITS STATE",
                     font=MONO_S, text_color=MUTED).pack(pady=14)

        p = self.panel(fr, "Tools")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        button(row, "GENERATE TEST KEY", width=170, command=self.dev_gen_key).pack(side="left")
        self.dev_gen_lbl = ctk.CTkLabel(row, text="TEST KEYS ONLY WORK WHILE --dev IS ON",
                                        font=MONO_S, text_color=MUTED)
        self.dev_gen_lbl.pack(side="left", padx=10)
        row2 = ctk.CTkFrame(p, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(0, 6))
        self.dev_ver = field(row2, "paste any key to test the verifier")
        self.dev_ver.pack(side="left", fill="x", expand=True)
        button(row2, "VERIFY", primary=True, width=100, command=self.dev_verify).pack(
            side="left", padx=(8, 0))
        self.dev_msg = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED,
                                    wraplength=640, justify="left")
        self.dev_msg.pack(anchor="w", padx=14, pady=(0, 12))

    def dev_open_gumroad(self):
        webbrowser.open("https://gumroad.com/products")

    def dev_save_conn(self):
        save_dev({"token": self.dev_token.get().strip(),
                  "product_id": self.dev_pid.get().strip()})

    def dev_load_sales(self):
        token = self.dev_token.get().strip()
        if not token:
            self.dev_sum.configure(text="PASTE AN ACCESS TOKEN FIRST", text_color=ALERT)
            return
        self.dev_save_conn()
        self.dev_load_btn.configure(state="disabled")
        self.dev_sum.configure(text="LOADING SALES...", text_color=MUTED)
        threading.Thread(target=self._sales_worker,
                         args=(token, self.dev_pid.get().strip()), daemon=True).start()

    def _sales_worker(self, token, pid):
        sales, err = gumroad_sales(token, pid)
        self.safe_after(lambda: self._sales_done(sales, err))

    @staticmethod
    def _sale_state(s):
        if s.get("refunded"):
            return "REFUNDED", ALERT
        if s.get("chargedback"):
            return "CHARGEBACK", ALERT
        if s.get("disputed") and not s.get("dispute_won"):
            return "DISPUTED", ALERT
        if s.get("license_disabled"):
            return "DISABLED", MUTED
        if s.get("ended") or s.get("subscription_ended_at"):
            return "ENDED", ALERT
        return "ACTIVE", ACCENT

    def _sales_done(self, sales, err):
        self.dev_load_btn.configure(state="normal")
        for w in self.dev_list.winfo_children():
            w.destroy()
        if err:
            self.dev_sum.configure(text=err, text_color=ALERT)
            return
        if not sales:
            self.dev_sum.configure(text="NO SALES FOUND FOR THAT PRODUCT", text_color=MUTED)
            return
        active = sum(1 for s in sales if self._sale_state(s)[0] == "ACTIVE")
        self.dev_sum.configure(text=f"{len(sales)} SALES - {active} ACTIVE - "
                                    f"{len(sales) - active} INACTIVE", text_color=TEXT)
        for s in sales:
            row = ctk.CTkFrame(self.dev_list, fg_color="transparent")
            row.pack(fill="x", pady=2, padx=6)
            email = str(s.get("email") or "-")
            key = str(s.get("license_key") or "-")
            shown = key if len(key) <= 24 else key[:11] + "..." + key[-6:]
            state, color = self._sale_state(s)
            for txt, w, col in ((str(s.get("created_at") or "")[:10], 92, MUTED),
                                (email[:28], 236, TEXT), (shown, 214, TEXT), (state, 92, color)):
                ctk.CTkLabel(row, text=txt, font=MONO_S, width=w, anchor="w",
                             text_color=col).pack(side="left")
            if key != "-":
                button(row, "COPY", width=64, command=lambda k=key: self.dev_copy(k)).pack(side="right")

    def dev_copy(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.dev_msg.configure(text="KEY COPIED TO CLIPBOARD", text_color=ACCENT)

    def dev_gen_key(self):
        key = "TEST-" + "-".join(
            "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
            for _ in range(3))
        self.clipboard_clear()
        self.clipboard_append(key)
        self.dev_gen_lbl.configure(text=key + "   (COPIED)", text_color=ACCENT)
        self.dev_ver.delete(0, "end")
        self.dev_ver.insert(0, key)
        self.dev_msg.configure(text="TEST KEY READY - PRESS VERIFY, OR ACTIVATE IT ON THE LICENSE PAGE",
                               text_color=MUTED)

    def dev_verify(self):
        key = self.dev_ver.get().strip()
        if not key:
            self.dev_msg.configure(text="PASTE A KEY FIRST", text_color=ALERT)
            return
        self.dev_msg.configure(text="CHECKING...", text_color=MUTED)
        threading.Thread(target=self._dev_verify_worker, args=(key,), daemon=True).start()

    def _dev_verify_worker(self, key):
        ok, msg, email = verify_license(key)
        text = msg + (f"   {email}" if email else "")
        color = ACCENT if ok else (ALERT if ok is False else MUTED)
        self.safe_after(lambda: self.dev_msg.configure(text=text, text_color=color))

    def check_license(self):
        # called shortly after launch; only hits the network when a recheck is actually due
        key = str(self.lic.get("key") or "")
        if not license_enabled() or not key or key.upper().startswith("TEST-"):
            return
        if self.lic.get("_signed") and self.lic.get("valid"):
            age = time.time() - float(self.lic.get("validated_at") or 0)
            if age < LICENSE_CONFIG["recheck_days"] * 86400:
                return
        # an unsigned legacy record verifies at every launch until one succeeds; a signed
        # record verifies when it is due or when it is already marked invalid
        threading.Thread(target=self._check_worker, args=(key,), daemon=True).start()

    def _check_worker(self, key):
        ok, _msg, email = verify_license(key)
        self.safe_after(lambda: self._check_done(key, ok, email))

    def _check_done(self, key, ok, email):
        if self.lic.get("key") != key:
            return
        if ok is True:
            self.lic.update(valid=True, validated_at=int(time.time()))
            if email:
                self.lic["email"] = email
            save_license(self.lic)
            _mark_license_signed(self.lic)
        elif ok is False:
            self.lic["valid"] = False
            save_license(self.lic)
            _mark_license_signed(self.lic)
        else:
            return          # offline - keep trusting the last known good state
        self.refresh_access()

    # ---- updates
    def auto_update(self):
        return bool(self.settings.get("updates", {}).get("auto_install", False))

    def set_auto_update(self, state):
        self.settings["updates"] = {**self.settings.get("updates", {}),
                                    "auto_install": bool(state)}
        try:
            save_settings(self.settings)
        except OSError:
            pass

    def check_updates(self, manual=False):
        if self._upd_busy:
            return
        if not (UPDATE_CONFIG["github_repo"] or UPDATE_CONFIG["feed_url"]):
            if manual:
                messagebox.showinfo(APP_NAME, "Add github_repo or feed_url to UPDATE_CONFIG first.")
            return
        self._upd_busy = True
        if manual:
            self.upd_lbl.configure(text="CHECKING FOR UPDATES...", text_color=MUTED)
        threading.Thread(target=self._upd_worker, args=(manual,), daemon=True).start()

    def _upd_worker(self, manual):
        info, err = fetch_update()
        self.safe_after(lambda: self._upd_done(info, err, manual))

    def _upd_done(self, info, err, manual):
        self._upd_busy = False
        if err:
            log_event(f"update check failed: {err}")
            self.upd_lbl.configure(text="", text_color=ALERT)
            if manual:
                messagebox.showinfo(APP_NAME, err)
            return
        self.update_info = info
        if version_tuple(info["version"]) > version_tuple(APP_VERSION):
            log_event(f"update available: {info['version']}")
            if self.auto_update() and getattr(sys, "frozen", False):
                self.upd_lbl.configure(text=f"UPDATING TO {info['version']}...", text_color=ACCENT)
                self._begin_download(info)
                return
            self.upd_lbl.configure(text=f"UPDATE {info['version']} - CLICK TO INSTALL",
                                   text_color=ACCENT)
            if manual:
                messagebox.showinfo(APP_NAME,
                                    f"Version {info['version']} is available.\n\n"
                                    "Click the orange UPDATE label in the bottom bar to install it.")
        else:
            log_event("update: up to date")
            self.upd_lbl.configure(text="UP TO DATE" if manual else "", text_color=MUTED)
            if manual:
                messagebox.showinfo(APP_NAME, f"You are on the latest version ({APP_VERSION}).")

    def install_update(self):
        if not self.update_info:
            self.check_updates(manual=True)
            return
        info = self.update_info
        if not messagebox.askyesno(
                APP_NAME, f"Install {APP_NAME} {info['version']}?\n\n"
                          "The app will close, replace itself, and reopen."):
            return
        self._begin_download(info)

    def _begin_download(self, info):
        self.upd_lbl.configure(text="DOWNLOADING 0%", text_color=ACCENT)
        dest = os.path.join(tempfile.gettempdir(), f"{APP_NAME}_{info['version']}.exe")
        threading.Thread(target=self._dl_worker, args=(info, dest), daemon=True).start()

    def _dl_worker(self, info, dest):
        last = [0]

        def progress(done, total):
            pct = int(done * 100 / total) if total else 0
            if pct >= last[0] + 5:
                last[0] = pct
                self.safe_after(lambda p=pct: self.upd_lbl.configure(text=f"DOWNLOADING {p}%"))

        ok, err = download_file(info["url"], dest, progress, info.get("sha256", ""))
        self.safe_after(lambda: self._dl_done(ok, err, dest))

    def _dl_done(self, ok, err, dest):
        if not ok:
            self.upd_lbl.configure(text="UPDATE FAILED - CLICK TO RETRY", text_color=ALERT)
            messagebox.showerror(APP_NAME, err)
            return
        if not getattr(sys, "frozen", False):
            self.upd_lbl.configure(text="UPDATER NEEDS THE .EXE", text_color=ALERT)
            messagebox.showinfo(APP_NAME, "Self-update only runs from the built .exe.\n"
                                          f"The new build was saved to:\n{dest}")
            return
        self.apply_update(dest)

    def apply_update(self, new_exe):
        exe = os.path.abspath(sys.executable)
        old = exe + ".old"
        bat = os.path.join(tempfile.gettempdir(), f"spaceflex_update_{os.getpid()}.bat")
        args = " ".join(f'"{a}"' if " " in a else a for a in sys.argv[1:])
        lines = [
            "@echo off",
            "setlocal",
            f'del "{old}" >nul 2>&1',            # stale copy from an earlier update
            "set /a tries=0",
            ":swap",
            "set /a tries+=1",
            "if %tries% gtr 90 exit /b",         # give up after ~3 minutes
            f'move /y "{exe}" "{old}" >nul 2>&1',   # rename even while it is running
            "if errorlevel 1 (",
            "  ping -n 2 127.0.0.1 >nul",
            "  goto swap",
            ")",
            f'move /y "{new_exe}" "{exe}" >nul 2>&1',
            "if errorlevel 1 (",                 # put the old one back
            f'  move /y "{old}" "{exe}" >nul 2>&1',
            "  exit /b",
            ")",
            f'start "" "{exe}" {args}'.rstrip(),
            "set /a dels=0",
            ":cleanup",                          # delete the old copy once it is unlocked
            "set /a dels+=1",
            f'del "{old}" >nul 2>&1',
            f'if exist "{old}" if %dels% lss 20 (',
            "  ping -n 2 127.0.0.1 >nul",
            "  goto cleanup",
            ")",
            '(goto) 2>nul & del "%~f0"',
        ]
        try:
            with open(bat, "w", encoding="utf-8") as f:
                f.write("\r\n".join(lines))
            subprocess.Popen(["cmd", "/c", bat], creationflags=NOWIN, close_fds=True)
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Could not start the updater:\n{e}")
            return
        self.on_close()

    # ---- disk analyzer
    def pg_disk(self, fr):
        self.head(fr, "DISK", "FIND THE FILES TAKING UP THE MOST SPACE IN A FOLDER OR DRIVE")
        p = self.panel(fr, "Scan")
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.disk_path = field(row, "folder or drive to scan")
        self.disk_path.insert(0, os.path.expanduser("~"))
        self.disk_path.pack(side="left", fill="x", expand=True)
        button(row, "BROWSE", width=90, command=self.browse_disk).pack(side="left", padx=(8, 0))
        self.disk_btn = button(row, "SCAN", primary=True, width=100, command=self.scan_disk)
        self.disk_btn.pack(side="left", padx=(8, 0))
        self.disk_status = ctk.CTkLabel(
            p, text="SCANNING A WHOLE DRIVE CAN TAKE A MINUTE OR MORE", font=MONO_S, text_color=MUTED)
        self.disk_status.pack(anchor="w", padx=14, pady=(0, 10))

        p = self.panel(fr, "Largest files found")
        self.disk_list = ctk.CTkFrame(p, fg_color="transparent")
        self.disk_list.pack(fill="x", padx=6, pady=(0, 10))

    def browse_disk(self):
        path = filedialog.askdirectory(title="Select a folder to scan")
        if path:
            self.disk_path.delete(0, "end")
            self.disk_path.insert(0, path)

    def scan_disk(self):
        root = self.disk_path.get().strip()
        if not os.path.isdir(root):
            messagebox.showinfo(APP_NAME, "Pick a folder that exists.")
            return
        self.disk_btn.configure(state="disabled")
        self.disk_status.configure(text="SCANNING...")
        threading.Thread(target=self._disk_worker, args=(root,), daemon=True).start()

    def _disk_worker(self, root):
        files = scan_largest(root)
        self.safe_after(lambda: self._disk_done(files))

    def _disk_done(self, files):
        for w in self.disk_list.winfo_children():
            w.destroy()
        if not files:
            ctk.CTkLabel(self.disk_list, text="NO FILES FOUND", font=MONO_S, text_color=MUTED).pack(pady=14)
        for path, size in files:
            r = ctk.CTkFrame(self.disk_list, fg_color="transparent")
            r.pack(fill="x", pady=3, padx=8)
            ctk.CTkLabel(r, text=fmt(size), font=DATA, text_color=ACCENT, width=90, anchor="w").pack(side="left")
            short = path if len(path) <= 70 else path[:30] + "..." + path[-37:]
            ctk.CTkLabel(r, text=short, font=DATA_S, text_color=TEXT, anchor="w").pack(
                side="left", padx=(6, 8), fill="x", expand=True)
            button(r, "SHOW", width=70, command=lambda p=path: self.reveal(p)).pack(side="right")
        self.disk_status.configure(text=f"TOP {len(files)} LARGEST FILES IN THIS FOLDER")
        self.disk_btn.configure(state="normal")

    def reveal(self, path):
        # Argument list, no shell: a scanned file name containing quotes or cmd
        # metacharacters must reach explorer as data, not be parsed by cmd.exe.
        # explorer returns 1 even when it succeeds, so the exit code is ignored.
        try:
            subprocess.run(["explorer", f"/select,{path}"], shell=False)
        except Exception:
            pass

    # ---- cleaner
    def pg_clean(self, fr):
        self.head(fr, "CLEANER", "SCAN, REVIEW, THEN REMOVE ONLY WHAT YOU CHOOSE")
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=26)
        self.scan_btn = button(row, "SCAN", primary=True, width=110, command=self.scan)
        self.scan_btn.pack(side="left")
        self.clean_btn = button(row, "CLEAN SELECTED", width=170, state="disabled", command=self.do_clean)
        self.clean_btn.pack(side="left", padx=10)
        self.clean_status = ctk.CTkLabel(row, text="", font=MONO_S, text_color=MUTED)
        self.clean_status.pack(side="left", padx=8)
        self.clist = ctk.CTkScrollableFrame(fr, fg_color=PANEL, corner_radius=RADIUS, border_width=1,
                                            border_color=BORDER)
        self.clist.pack(fill="both", expand=True, padx=26, pady=14)
        self.found, self.cvars = {}, {}
        self._recycle_unknown = False

    def scan(self):
        self.scan_btn.configure(state="disabled")
        self.clean_btn.configure(state="disabled")
        self.clean_status.configure(text="SCANNING...")
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        res = {}
        for name, paths in TARGETS.items():
            files = collect(paths)
            res[name] = (files, sum(fsize(f) for f in files))
        if winreg:
            bin_size = recycle_size()
            self._recycle_unknown = bin_size is None
            res[RECYCLE] = ([], bin_size or 0)
        self.safe_after(lambda: self._scan_done(res))

    def _scan_done(self, res):
        for w in self.clist.winfo_children():
            w.destroy()
        self.found, self.cvars, total = res, {}, 0
        for name, (files, size) in res.items():
            total += size
            # "N/A" rather than "0 B" when the shell could not report the bin at all
            shown = "N/A" if name == RECYCLE and self._recycle_unknown else fmt(size)
            cb = checkbox(self.clist, f"{name:<22} {shown:>10}" +
                          (f"   {len(files)} files" if files else ""), font=DATA)
            cb.select()
            cb.pack(anchor="w", pady=7, padx=12)
            self.cvars[name] = cb
        self.clean_status.configure(text=f"{fmt(total)} RECLAIMABLE")
        self.scan_btn.configure(state="normal")
        self.clean_btn.configure(state="normal" if total else "disabled")

    def do_clean(self):
        chosen = [n for n, cb in self.cvars.items() if cb.get()]
        if chosen and messagebox.askyesno(APP_NAME, "Permanently delete:\n\n" + "\n".join(chosen)):
            self.clean_btn.configure(state="disabled")
            threading.Thread(target=self._clean, args=(chosen,), daemon=True).start()

    def _clean(self, chosen):
        freed = skipped = 0
        bin_kept = bin_unknown = False
        for name in chosen:
            if name == RECYCLE:
                # measure it rather than trusting it: only bytes that actually left the
                # bin count as freed, and a failed empty is reported as such
                before = recycle_size()
                try:
                    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
                except Exception:
                    pass
                after = recycle_size()
                if before is None or after is None:
                    # cannot measure it, so claim no bytes and say so
                    bin_unknown = True
                else:
                    got = max(before - after, 0)
                    freed += got
                    bin_kept = bin_kept or bool(before and not got)
                continue
            for f in self.found[name][0]:
                s = fsize(f)
                try:
                    os.remove(f)
                    freed += s
                except OSError:
                    skipped += 1
        msg = f"DONE - {fmt(freed)} FREED"
        if skipped:
            msg += f"   ({skipped} IN USE, SKIPPED)"
        if bin_kept:
            msg += "   |   RECYCLE BIN NOT EMPTIED"
        if bin_unknown:
            msg += "   |   RECYCLE BIN SIZE UNKNOWN - NOT COUNTED"
        log_event("clean: " + msg)
        self.safe_after(lambda: (self.clean_status.configure(text=msg), self.scan_btn.configure(state="normal")))

    # ---- background
    def pg_background(self, fr):
        self.head(fr, "BACKGROUND", "CLOSE APPS YOU ARE NOT USING. NOTHING IS UNINSTALLED.")
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=26)
        button(row, "RESCAN", width=90, command=self.refresh_background).pack(side="left")
        self.bg_sel_btn = button(row, "SELECT ALL", width=110, command=self.toggle_select_all)
        self.bg_sel_btn.pack(side="left", padx=(8, 0))
        self.bg_kill_all = button(row, "STOP ALL", primary=True, width=100,
                                  command=self.stop_all_background)
        self.bg_kill_all.pack(side="left", padx=(8, 0))
        self.bg_kill = button(row, "CLOSE SELECTED", width=160, command=self.close_background)
        self.bg_kill.pack(side="left", padx=(8, 0))
        self.bg_status = ctk.CTkLabel(row, text="", font=MONO_S, text_color=MUTED)
        self.bg_status.pack(side="left", padx=8)

        self.bg_list = ctk.CTkScrollableFrame(
            fr, fg_color=PANEL, corner_radius=RADIUS, border_width=1, border_color=BORDER,
            scrollbar_fg_color=PANEL, scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=MUTED)
        self.bg_list.pack(fill="both", expand=True, padx=26, pady=(12, 8))
        ctk.CTkLabel(fr, font=MONO_S, text_color=MUTED, justify="left",
                     text="ONLY KNOWN-SAFE APPS CAN BE CLOSED - WINDOWS, DRIVERS AND SECURITY "
                          "ARE NEVER TOUCHED.  APPS YOU CLOSE CAN BE REOPENED NORMALLY.\n"
                          "HARDWARE (VENDOR) AND SYNC APPS START UNTICKED - TICK THEM ONLY IF YOU MEAN TO.\n"
                          "TO STOP THEM COMING BACK AT SIGN-IN, USE THE STARTUP PAGE."
                     ).pack(anchor="w", padx=26, pady=(0, 12))
        self.bg_vars = {}
        # no scan here - show() refreshes this page every time it is opened

    def refresh_background(self, status=""):
        for w in self.bg_list.winfo_children():
            w.destroy()
        self.bg_vars, self.bg_safe = {}, set()
        ctk.CTkLabel(self.bg_list, text="SCANNING...", font=MONO_S,
                     text_color=MUTED).pack(anchor="w", padx=12, pady=10)
        self.bg_status.configure(text="SCANNING...")
        for b in (self.bg_kill, self.bg_kill_all, self.bg_sel_btn):
            b.configure(state="disabled")
        self.background_scan("background", self._scan_background_apps,
                             lambda res: self._background_done(res, status))

    @staticmethod
    def _scan_background_apps():
        apps = scan_closeable()
        return apps, scan_heavy([g["label"] for g in apps])

    def _background_done(self, result, status=""):
        for w in self.bg_list.winfo_children():
            w.destroy()
        self.bg_vars, self.bg_safe = {}, set()
        apps, heavy = result if result else ([], [])
        total = sum(g["ram"] for g in apps)
        self._bg_section("SAFE TO CLOSE")
        self._bg_header()
        if not apps:
            ctk.CTkLabel(self.bg_list,
                         text=("NOTHING FROM THE SAFE LIST IS RUNNING." if result is not None else
                               "COULD NOT READ THE PROCESS LIST."),
                         font=MONO_S, text_color=MUTED).pack(anchor="w", padx=12, pady=10)
        for g in apps:
            self._bg_row(g)
        if heavy:
            self._bg_section("OTHER LARGE APPS - NOT ON THE SAFE LIST, TICK ONLY WHAT YOU RECOGNISE",
                             MUTED)
            self._bg_header()
            for g in heavy:
                self._bg_row(g, muted=True, safe=False)
        self.bg_status.configure(text=status or f"{len(apps)} APPS - {fmt(total)} CLOSEABLE")
        for b in (self.bg_kill, self.bg_kill_all, self.bg_sel_btn):
            b.configure(state="normal")
        self._sync_sel_btn()

    def _bg_section(self, text, color=ACCENT):
        ctk.CTkLabel(self.bg_list, text=text, font=MONO_S, text_color=color).pack(
            anchor="w", padx=12, pady=(12, 4))

    def _bg_header(self):
        row = ctk.CTkFrame(self.bg_list, fg_color="transparent")
        row.pack(fill="x", padx=8)
        ctk.CTkLabel(row, text="", width=28).pack(side="left")
        ctk.CTkLabel(row, text="APP", font=DATA_S, text_color=MUTED, width=210,
                     anchor="w").pack(side="left", padx=(10, 0))
        ctk.CTkLabel(row, text="TYPE", font=DATA_S, text_color=MUTED, width=80,
                     anchor="w").pack(side="left")
        ctk.CTkLabel(row, text="PROCS", font=DATA_S, text_color=MUTED, width=60,
                     anchor="w").pack(side="left")
        ctk.CTkLabel(row, text="MEMORY", font=DATA_S, text_color=MUTED, width=90,
                     anchor="e").pack(side="right", padx=(0, 8))

    def _bg_row(self, g, muted=False, safe=True):
        row = ctk.CTkFrame(self.bg_list, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=2)
        cb = checkbox(row, "", width=28, **(({"command": self._sync_sel_btn}) if safe else {}))
        cb.pack(side="left")
        # safe apps start ticked so STOP ALL works without any checking; hardware and sync
        # apps are the exception and stay off until you tick them yourself
        if safe and g["group"] not in OPT_IN_GROUPS:
            cb.select()
        ctk.CTkLabel(row, text=g["label"], font=DATA, text_color=MUTED if muted else TEXT,
                     width=210, anchor="w").pack(side="left", padx=(10, 0))
        ctk.CTkLabel(row, text=g["group"], font=DATA_S, text_color=MUTED,
                     width=80, anchor="w").pack(side="left")
        ctk.CTkLabel(row, text=f"{len(g['pids'])} PROC", font=DATA_S, text_color=MUTED,
                     width=60, anchor="w").pack(side="left")
        ctk.CTkLabel(row, text=fmt(g["ram"]), font=DATA, text_color=ACCENT,
                     width=90, anchor="e").pack(side="right", padx=(0, 8))
        key = f"{g['label']}|{g['pids'][0]}"
        self.bg_vars[key] = (cb, g)
        if safe:
            self.bg_safe.add(key)

    def _bulk_rows(self):
        """Rows SELECT ALL / CLEAR may touch: safe apps, minus the opt-in VENDOR and SYNC groups."""
        return [cb for key, (cb, g) in self.bg_vars.items()
                if key in self.bg_safe and g["group"] not in OPT_IN_GROUPS]

    def _sync_sel_btn(self):
        bulk = self._bulk_rows()
        self.bg_sel_btn.configure(
            text="CLEAR" if bulk and all(cb.get() for cb in bulk) else "SELECT ALL")

    def toggle_select_all(self):
        """Ticks every safe app except VENDOR and SYNC, which can only be ticked one by one."""
        bulk = self._bulk_rows()
        if not bulk:
            return
        turn_on = not all(cb.get() for cb in bulk)
        for cb in bulk:
            cb.select() if turn_on else cb.deselect()
        self._sync_sel_btn()

    def stop_all_background(self):
        """Closes the ticked safe-to-close apps - the safe section only, never the heavy apps."""
        chosen = [g for key, (cb, g) in self.bg_vars.items() if key in self.bg_safe and cb.get()]
        if not chosen:
            messagebox.showinfo(APP_NAME, "Tick the safe apps you want to close, or press SELECT ALL first.")
            return
        self._confirm_and_close(chosen)

    def close_background(self):
        chosen = [g for cb, g in self.bg_vars.values() if cb.get()]
        if not chosen:
            messagebox.showinfo(APP_NAME, "Tick the apps you want to close first.")
            return
        self._confirm_and_close(chosen)

    def _confirm_and_close(self, chosen):
        names = "\n".join(f"  {g['label']}" for g in chosen)
        if not messagebox.askyesno(
                APP_NAME, f"Close {len(chosen)} app{'s' if len(chosen) != 1 else ''} and free about "
                          f"{fmt(sum(g['ram'] for g in chosen))}?\n\n"
                          f"{names}\n\nUnsaved work in these apps will be lost."):
            return
        for b in (self.bg_kill, self.bg_kill_all, self.bg_sel_btn):
            b.configure(state="disabled")
        self.bg_status.configure(text="CLOSING...")
        self._bg_msg = None
        threading.Thread(target=self._bg_close, args=(chosen,), daemon=True).start()
        self.after(200, self._bg_watch)

    def _bg_watch(self):
        # Polled from the main thread, so it works even before the window's
        # mainloop owns the Tk queue.
        if self._closing:
            return
        if self._bg_msg is None:
            self.after(200, self._bg_watch)
        else:
            msg, self._bg_msg = self._bg_msg, None
            self.refresh_background(msg)

    def _bg_close(self, chosen):
        by_label = stoppable_by_label()
        sent, still, denied, reused = [], set(), set(), set()
        for g in chosen:
            expected = {n.lower() for n in (by_label.get(g["label"]) or [g["label"].lower()])}
            for pid in g["pids"]:
                try:
                    p = psutil.Process(pid)
                except psutil.Error:
                    continue            # already exited before we got to it
                try:
                    name = (p.name() or "").lower()
                except psutil.Error:
                    continue
                if name not in expected:
                    reused.add(pid)     # this pid is a different app than the one scanned
                    continue
                try:
                    p.terminate()
                except psutil.AccessDenied:
                    denied.add(pid)
                    still.add(pid)
                except psutil.NoSuchProcess:
                    pass                # it closed in the meantime
                except psutil.Error:
                    still.add(pid)      # could not signal it - do not claim it closed
                else:
                    sent.append(p)
        try:                     # one shared wait instead of 2s per process
            _gone, alive = psutil.wait_procs(sent, timeout=2.5)
        except Exception:
            alive = sent
        for p in alive:
            try:
                p.kill()
            except psutil.AccessDenied:
                denied.add(p.pid)
                still.add(p.pid)
            except psutil.Error:
                pass                # the survivor check below decides
        for p in sent:
            try:
                if p.is_running():
                    still.add(p.pid)
            except psutil.Error:
                pass                # NoSuchProcess -> it really did close
        # a group counts as closed only when every one of its processes is gone and at
        # least one of them was actually signalled by us (all-gone-before is not a win)
        hit = {p.pid for p in sent}
        done = [g for g in chosen
                if set(g["pids"]) & hit and not (set(g["pids"]) & still)]
        msg = (f"CLOSED {len(done)} APP{'S' if len(done) != 1 else ''} - "
               f"{fmt(sum(g['ram'] for g in done))} FREED")
        notes = []
        stuck = sorted({g["label"] for g in chosen if (set(g["pids"]) & still) - denied})
        if stuck:
            shown = ", ".join(stuck[:3]) + ("..." if len(stuck) > 3 else "")
            notes.append(f"{len(stuck)} STILL RUNNING ({shown}) - PROTECTED OR RESTARTING")
        if denied:
            notes.append(f"{len(denied)} NEEDED ADMINISTRATOR")
        if reused:
            notes.append(f"{len(reused)} CHANGED SINCE THE SCAN - LEFT ALONE")
        if notes:
            msg += "   |   " + "   |   ".join(notes)
        elif not done:
            msg = "NOTHING WAS RUNNING - NOTHING TO CLOSE"
        self._bg_msg = msg

    # ---- startup
    def pg_start(self, fr):
        self.head(fr, "STARTUP", "CHOOSE WHAT LAUNCHES AT SIGN-IN. NOTHING IS UNINSTALLED.")
        p = self.panel(fr, "Background")
        self.start_win = self._toggle_row(p, "Start with Windows", on=self._autostart_state)
        self.start_win.on_flip = self.set_autostart
        self._start_toggles.append(self.start_win)
        self.tray_toggle = self._toggle_row(
            p, "Keep running in the tray when the window closes",
            on=self.access != "expired" and bool(self._bg_cfg().get("tray")))
        self.tray_toggle.on_flip = self.set_tray
        if self.access == "expired":
            self.tray_toggle.configure(state="disabled")
        self.tray_note = ctk.CTkLabel(p, text="", font=MONO_S, text_color=MUTED,
                                      wraplength=640, justify="left")
        self.tray_note.pack(anchor="w", padx=14, pady=(0, 10))
        self._update_tray_note()
        button(fr, "REFRESH", width=110, command=self.refresh_startup).pack(anchor="w", padx=26)
        self.slist = ctk.CTkScrollableFrame(fr, fg_color=PANEL, corner_radius=RADIUS, border_width=1,
                                            border_color=BORDER)
        self.slist.pack(fill="both", expand=True, padx=26, pady=14)
        self.refresh_startup()

    def refresh_startup(self):
        for w in self.slist.winfo_children():
            w.destroy()
        items = list_startup()
        if not items:
            ctk.CTkLabel(self.slist, text="NO STARTUP ITEMS FOUND", font=MONO_S,
                         text_color=MUTED).pack(pady=20)
        for name, scope, hn, on in items:
            # the app's own Run value keeps the legacy SpaceFlex name for compatibility;
            # show it as Fettle without changing the registry value toggle() rewrites
            shown = startup_display_name(name)
            row = ctk.CTkFrame(self.slist, fg_color="transparent")
            row.pack(fill="x", pady=6, padx=8)
            Toggle(row, on=on, command=lambda state, h=hn, n=name: self.toggle(h, n, state)).pack(side="left")
            ctk.CTkLabel(row, text=shown, font=MONO_B, text_color=TEXT).pack(side="left", padx=(12, 0))
            ctk.CTkLabel(row, text=f"   {scope}", font=MONO_S, text_color=MUTED).pack(side="left")

    def toggle(self, hn, name, state):
        try:
            set_startup(hn, name, state)
        except OSError:
            messagebox.showerror(APP_NAME, "Could not change this item. Run as administrator and try again.")
            self.refresh_startup()


def clean_stale_update():
    """Remove a <exe>.old the updater's retry loop gave up on before it could delete it."""
    if not getattr(sys, "frozen", False):
        return
    try:
        os.remove(sys.executable + ".old")
    except OSError:
        pass                # still locked by the running copy - the updater's loop gets it


if __name__ == "__main__":
    install_crash_log()
    if not claim_single_instance():
        log_event("second copy refused")
        # a manual launch is told why nothing opened; the autostart copy stays silent
        if "--minimized" not in sys.argv:
            messagebox.showinfo(APP_NAME, f"{APP_NAME} is already running - look for its window "
                                          "in the taskbar.")
        sys.exit(0)
    clean_stale_update()
    App().mainloop()
