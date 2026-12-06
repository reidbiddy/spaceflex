"""
PCTune 2.0 - PC optimizer with Game Mode (Windows)
Requires: pip install psutil customtkinter
Build:    pyinstaller --onefile --windowed --uac-admin --collect-all customtkinter --name PCTune pctune_v2.py
"""
import ctypes
import glob
import os
import subprocess
import threading
from tkinter import messagebox

import customtkinter as ctk
import psutil

try:
    import winreg
except ImportError:
    winreg = None

APP_NAME = "PCTune"   # <- your brand name
APP_VERSION = "2.0.0"
ACCENT = "#7c5cff"
CARD = "#1e1e2e"
NOWIN = 0x08000000    # hide console windows for subprocesses

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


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
    try:
        i = RBInfo()
        i.cbSize = ctypes.sizeof(i)
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(i))
        return int(i.size)
    except Exception:
        return 0


# startup helpers
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
HIVES = [("Current user", "HKEY_CURRENT_USER"), ("All users", "HKEY_LOCAL_MACHINE")]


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
                        name, cmd, _t = winreg.EnumValue(k, i)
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


def set_startup(hn, name, on):
    with winreg.CreateKeyEx(getattr(winreg, hn), APPROVED, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, (b"\x02" if on else b"\x03") + b"\x00" * 11)


# game mode helpers
HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a69e23a8c635"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
BACKGROUND_APPS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
                   "discord.exe", "spotify.exe", "onedrive.exe", "teams.exe", "ms-teams.exe",
                   "skype.exe", "dropbox.exe"}


def powercfg(*args):
    return subprocess.run(["powercfg", *args], capture_output=True, text=True, creationflags=NOWIN)


def set_high_performance():
    if powercfg("/setactive", HIGH_PERF).returncode == 0:
        return True
    out = powercfg("-duplicatescheme", HIGH_PERF).stdout.split()   # plan hidden on some laptops
    guid = next((t for t in out if len(t) == 36 and t.count("-") == 4), None)
    return bool(guid) and powercfg("/setactive", guid).returncode == 0


def active_plan():
    out = powercfg("/getactivescheme").stdout.split()
    return next((t for t in out if len(t) == 36 and t.count("-") == 4), None)


def set_windows_game_mode(on):
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar")
    winreg.SetValueEx(k, "AutoGameModeEnabled", 0, winreg.REG_DWORD, int(on))


# ------------------------------------------------------------ GUI
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("960x640")
        self.minsize(880, 580)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.prev_plan = None

        side = ctk.CTkFrame(self, width=200, corner_radius=0, fg_color="#14141f")
        side.grid(row=0, column=0, sticky="ns")
        ctk.CTkLabel(side, text=APP_NAME, font=("Segoe UI", 28, "bold"),
                     text_color=ACCENT).pack(padx=24, pady=(28, 24))
        self.pages, self.nav = {}, {}
        for name, build in {"Dashboard": self.pg_dash, "Game Mode": self.pg_game,
                            "Cleaner": self.pg_clean, "Startup": self.pg_start}.items():
            page = ctk.CTkFrame(self, fg_color="transparent")
            self.pages[name] = page
            build(page)
            b = ctk.CTkButton(side, text=name, anchor="w", height=42, corner_radius=8,
                              font=("Segoe UI", 14), fg_color="transparent",
                              hover_color="#2a2a40", command=lambda n=name: self.show(n))
            b.pack(fill="x", padx=14, pady=3)
            self.nav[name] = b
        ctk.CTkLabel(side, text=f"v{APP_VERSION}", text_color="gray").pack(side="bottom", pady=14)
        self.show("Dashboard")
        self.after(400, self.tick)

    def show(self, name):
        for n, p in self.pages.items():
            p.grid_forget()
            self.nav[n].configure(fg_color=ACCENT if n == name else "transparent")
        self.pages[name].grid(row=0, column=1, sticky="nsew", padx=(0, 8))

    def head(self, fr, title, sub):
        ctk.CTkLabel(fr, text=title, font=("Segoe UI", 26, "bold")).pack(anchor="w", padx=28, pady=(26, 0))
        ctk.CTkLabel(fr, text=sub, text_color="gray").pack(anchor="w", padx=28, pady=(0, 14))

    def card(self, fr, **kw):
        c = ctk.CTkFrame(fr, corner_radius=14, fg_color=CARD, **kw)
        c.pack(fill="x", padx=28, pady=7)
        return c

    # ---- dashboard
    def pg_dash(self, fr):
        self.head(fr, "Dashboard", "Live view of how your PC is doing right now")
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=22)
        self.gauge = {}
        for n in ("CPU", "Memory", "Disk"):
            c = ctk.CTkFrame(row, corner_radius=14, fg_color=CARD)
            c.pack(side="left", expand=True, fill="x", padx=6)
            ctk.CTkLabel(c, text=n, text_color="gray").pack(pady=(14, 0))
            v = ctk.CTkLabel(c, text="0%", font=("Segoe UI", 34, "bold"))
            v.pack()
            bar = ctk.CTkProgressBar(c, progress_color=ACCENT)
            bar.pack(fill="x", padx=18, pady=(4, 6))
            d = ctk.CTkLabel(c, text="", text_color="gray", font=("Segoe UI", 11))
            d.pack(pady=(0, 14))
            self.gauge[n] = (v, bar, d)
        c = self.card(fr)
        ctk.CTkLabel(c, text="Top memory users", font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        self.toplbl = [ctk.CTkLabel(c, text="", anchor="w") for _ in range(6)]
        for l in self.toplbl:
            l.pack(fill="x", padx=18)
        ctk.CTkLabel(c, text="").pack(pady=4)

    def tick(self):
        cpu, mem = psutil.cpu_percent(), psutil.virtual_memory()
        try:
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/")
        except Exception:
            disk = None
        data = {"CPU": (cpu, f"{psutil.cpu_count()} threads"),
                "Memory": (mem.percent, f"{fmt(mem.used)} of {fmt(mem.total)}")}
        if disk:
            data["Disk"] = (disk.percent, f"{fmt(disk.free)} free")
        for n, (pct, txt) in data.items():
            v, bar, d = self.gauge[n]
            v.configure(text=f"{pct:.0f}%")
            bar.set(pct / 100)
            d.configure(text=txt)
        use = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                use[p.info["name"]] = use.get(p.info["name"], 0) + p.info["memory_info"].rss
            except Exception:
                pass
        for lbl, (n, r) in zip(self.toplbl, sorted(use.items(), key=lambda x: -x[1])):
            lbl.configure(text=f"{n}   -   {fmt(r)}")
        self.after(3000, self.tick)

    # ---- game mode
    def pg_game(self, fr):
        self.head(fr, "Game Mode", "Free up resources before you play. Everything can be undone.")
        c = self.card(fr)
        self.sw_plan = ctk.CTkSwitch(c, text="Switch to High Performance power plan", progress_color=ACCENT)
        self.sw_gm = ctk.CTkSwitch(c, text="Turn on Windows Game Mode", progress_color=ACCENT)
        for s in (self.sw_plan, self.sw_gm):
            s.select()
            s.pack(anchor="w", padx=18, pady=8)

        c = self.card(fr)
        top = ctk.CTkFrame(c, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(12, 0))
        ctk.CTkLabel(top, text="Close background apps (save your work first)",
                     font=("Segoe UI", 14, "bold")).pack(side="left")
        ctk.CTkButton(top, text="Refresh", width=80, fg_color="#2a2a40", command=self.refresh_apps).pack(side="right")
        self.app_frame = ctk.CTkScrollableFrame(c, height=120, fg_color="transparent")
        self.app_frame.pack(fill="x", padx=12, pady=8)
        self.app_vars = {}

        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=28, pady=4)
        ctk.CTkButton(row, text="Activate Game Mode", fg_color=ACCENT, height=40,
                      font=("Segoe UI", 14, "bold"), command=self.activate).pack(side="left")
        ctk.CTkButton(row, text="Restore settings", fg_color="#2a2a40", height=40,
                      command=self.restore).pack(side="left", padx=10)
        self.game_status = ctk.CTkLabel(row, text="", text_color="gray")
        self.game_status.pack(side="left", padx=10)

        c = self.card(fr)
        ctk.CTkLabel(c, text="Boost a running game (set CPU priority to High)",
                     font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(12, 4))
        r = ctk.CTkFrame(c, fg_color="transparent")
        r.pack(fill="x", padx=18, pady=(0, 14))
        self.game_menu = ctk.CTkOptionMenu(r, values=["(refresh)"], width=280, fg_color="#2a2a40",
                                           button_color=ACCENT)
        self.game_menu.pack(side="left")
        ctk.CTkButton(r, text="Boost", width=90, fg_color=ACCENT, command=self.boost).pack(side="left", padx=10)
        self.refresh_apps()

    def refresh_apps(self):
        for w in self.app_frame.winfo_children():
            w.destroy()
        self.app_vars = {}
        mem = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                n = (p.info["name"] or "").lower()
                mem[n] = mem.get(n, 0) + p.info["memory_info"].rss
            except Exception:
                pass
        found = [(n, m) for n, m in mem.items() if n in BACKGROUND_APPS]
        for n, m in sorted(found, key=lambda x: -x[1]):
            cb = ctk.CTkCheckBox(self.app_frame, text=f"{n}  ({fmt(m)})", fg_color=ACCENT)
            cb.pack(anchor="w", pady=3, padx=6)
            self.app_vars[n] = cb
        if not found:
            ctk.CTkLabel(self.app_frame, text="No known background apps are running.",
                         text_color="gray").pack(pady=10)
        top = [n for n, _ in sorted(mem.items(), key=lambda x: -x[1])[:30]]
        self.game_menu.configure(values=top or ["(none)"])
        if top:
            self.game_menu.set(top[0])

    def activate(self):
        msgs = []
        if self.sw_plan.get():
            self.prev_plan = self.prev_plan or active_plan()
            msgs.append("High Performance on" if set_high_performance() else "power plan unchanged")
        if self.sw_gm.get() and winreg:
            set_windows_game_mode(True)
            msgs.append("Game Mode on")
        closed = 0
        for name, cb in self.app_vars.items():
            if cb.get():
                for p in psutil.process_iter(["name"]):
                    if (p.info["name"] or "").lower() == name:
                        try:
                            p.terminate()
                            closed += 1
                        except Exception:
                            pass
        if closed:
            msgs.append(f"closed {closed} processes")
        self.game_status.configure(text=", ".join(msgs) or "Nothing selected")
        self.after(1500, self.refresh_apps)

    def restore(self):
        powercfg("/setactive", self.prev_plan or BALANCED)
        self.game_status.configure(text="Power plan restored")

    def boost(self):
        name, done = self.game_menu.get(), 0
        for p in psutil.process_iter(["name"]):
            if p.info["name"] == name:
                try:
                    p.nice(psutil.HIGH_PRIORITY_CLASS)
                    done += 1
                except Exception:
                    pass
        self.game_status.configure(text=f"{name}: priority set to High" if done else
                                   "Could not change priority (try running as administrator)")

    # ---- cleaner
    def pg_clean(self, fr):
        self.head(fr, "Cleaner", "Scan first, review the results, then clean only what you choose")
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x", padx=28)
        self.scan_btn = ctk.CTkButton(row, text="Scan", fg_color=ACCENT, width=110, command=self.scan)
        self.scan_btn.pack(side="left")
        self.clean_btn = ctk.CTkButton(row, text="Clean selected", fg_color="#2a2a40", width=130,
                                       state="disabled", command=self.do_clean)
        self.clean_btn.pack(side="left", padx=10)
        self.clean_status = ctk.CTkLabel(row, text="", text_color="gray")
        self.clean_status.pack(side="left", padx=10)
        self.clist = ctk.CTkScrollableFrame(fr, fg_color=CARD, corner_radius=14)
        self.clist.pack(fill="both", expand=True, padx=28, pady=14)
        self.found, self.cvars = {}, {}

    def scan(self):
        self.scan_btn.configure(state="disabled")
        self.clean_btn.configure(state="disabled")
        self.clean_status.configure(text="Scanning...")
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        res = {}
        for name, paths in TARGETS.items():
            files = collect(paths)
            res[name] = (files, sum(fsize(f) for f in files))
        if winreg:
            res[RECYCLE] = ([], recycle_size())
        self.after(0, lambda: self._scan_done(res))

    def _scan_done(self, res):
        for w in self.clist.winfo_children():
            w.destroy()
        self.found, self.cvars, total = res, {}, 0
        for name, (files, size) in res.items():
            total += size
            cb = ctk.CTkCheckBox(self.clist, fg_color=ACCENT, font=("Segoe UI", 13),
                                 text=f"{name}   -   {fmt(size)}" + (f"   ({len(files)} files)" if files else ""))
            cb.select()
            cb.pack(anchor="w", pady=7, padx=10)
            self.cvars[name] = cb
        self.clean_status.configure(text=f"Found {fmt(total)} that can be removed")
        self.scan_btn.configure(state="normal")
        self.clean_btn.configure(state="normal" if total else "disabled", fg_color=ACCENT if total else "#2a2a40")

    def do_clean(self):
        chosen = [n for n, cb in self.cvars.items() if cb.get()]
        if chosen and messagebox.askyesno(APP_NAME, "Permanently delete:\n\n" + "\n".join(chosen)):
            self.clean_btn.configure(state="disabled")
            threading.Thread(target=self._clean, args=(chosen,), daemon=True).start()

    def _clean(self, chosen):
        freed = skipped = 0
        for name in chosen:
            if name == RECYCLE:
                freed += self.found[name][1]
                try:
                    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
                except Exception:
                    pass
                continue
            for f in self.found[name][0]:
                s = fsize(f)
                try:
                    os.remove(f)
                    freed += s
                except OSError:
                    skipped += 1
        msg = f"Done - freed about {fmt(freed)}" + (f" ({skipped} files in use were skipped)" if skipped else "")
        self.after(0, lambda: (self.clean_status.configure(text=msg), self.scan_btn.configure(state="normal")))

    # ---- startup
    def pg_start(self, fr):
        self.head(fr, "Startup", "Choose which programs launch when you sign in (nothing is uninstalled)")
        ctk.CTkButton(fr, text="Refresh", width=100, fg_color="#2a2a40",
                      command=self.refresh_startup).pack(anchor="w", padx=28)
        self.slist = ctk.CTkScrollableFrame(fr, fg_color=CARD, corner_radius=14)
        self.slist.pack(fill="both", expand=True, padx=28, pady=14)
        self.refresh_startup()

    def refresh_startup(self):
        for w in self.slist.winfo_children():
            w.destroy()
        items = list_startup()
        if not items:
            ctk.CTkLabel(self.slist, text="No startup items found.", text_color="gray").pack(pady=20)
        for name, scope, hn, on in items:
            row = ctk.CTkFrame(self.slist, fg_color="transparent")
            row.pack(fill="x", pady=5, padx=8)
            ctk.CTkLabel(row, text=name, font=("Segoe UI", 13, "bold")).pack(side="left")
            ctk.CTkLabel(row, text=f"  {scope}", text_color="gray").pack(side="left")
            sw = ctk.CTkSwitch(row, text="", progress_color=ACCENT, width=46)
            sw.pack(side="right")
            if on:
                sw.select()
            sw.configure(command=lambda s=sw, h=hn, n=name: self.toggle(s, h, n))

    def toggle(self, sw, hn, name):
        try:
            set_startup(hn, name, bool(sw.get()))
        except OSError:
            messagebox.showerror(APP_NAME, "Could not change this item. Run as administrator and try again.")
            self.refresh_startup()


if __name__ == "__main__":
    App().mainloop()
