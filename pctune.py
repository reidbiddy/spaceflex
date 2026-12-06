"""
PCTune - a simple, honest PC optimizer for Windows.

Features
  * Dashboard: live CPU / RAM / disk usage and the top memory-hungry programs
  * Cleaner:   scan first, review, then remove junk files (temp, caches, recycle bin)
  * Startup:   see and enable/disable programs that launch at login

Requires: Python 3.9+, psutil   (pip install psutil)
Build an .exe: pip install pyinstaller && pyinstaller --onefile --windowed --name PCTune pctune.py
"""
import ctypes
import glob
import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import psutil

try:
    import winreg
except ImportError:  # not on Windows
    winreg = None

APP_NAME = "PCTune"          # <- change to your own brand name
APP_VERSION = "1.0.0"


# ----------------------------------------------------------------- helpers
def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def walk_files(root):
    for dirpath, _dirs, files in os.walk(root, onerror=lambda e: None):
        for f in files:
            yield os.path.join(dirpath, f)


# ----------------------------------------------------------------- cleaner
LOCAL = os.environ.get("LOCALAPPDATA", "")
WINDIR = os.environ.get("SystemRoot", r"C:\Windows")

# name -> list of directories (or glob patterns) whose files are safe to delete
CLEAN_TARGETS = {
    "User temp files": [os.environ.get("TEMP", "")],
    "Windows temp files": [os.path.join(WINDIR, "Temp")],
    "Thumbnail cache": [os.path.join(LOCAL, r"Microsoft\Windows\Explorer\thumbcache_*.db")],
    "Internet cache": [os.path.join(LOCAL, r"Microsoft\Windows\INetCache")],
    "Chrome cache": [os.path.join(LOCAL, r"Google\Chrome\User Data\Default\Cache\Cache_Data")],
    "Edge cache": [os.path.join(LOCAL, r"Microsoft\Edge\User Data\Default\Cache\Cache_Data")],
}
RECYCLE = "Recycle Bin"


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32),
                ("i64Size", ctypes.c_int64),
                ("i64NumItems", ctypes.c_int64)]


def recycle_bin_size() -> int:
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        return int(info.i64Size)
    except Exception:
        return 0


def empty_recycle_bin():
    # 0x7 = no confirmation, no progress UI, no sound
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)


def collect_files(paths):
    files = []
    for p in paths:
        if not p:
            continue
        if "*" in p:
            files.extend(f for f in glob.glob(p) if os.path.isfile(f))
        elif os.path.isdir(p):
            files.extend(walk_files(p))
    return files


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# ----------------------------------------------------------------- startup
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
HIVES = [("HKCU", "Current user", "HKEY_CURRENT_USER"),
         ("HKLM", "All users", "HKEY_LOCAL_MACHINE")]


def _hive(name):
    return getattr(winreg, name)


def list_startup():
    items = []
    if winreg is None:
        return items
    for _short, label, hive_name in HIVES:
        hive = _hive(hive_name)
        try:
            with winreg.OpenKey(hive, RUN_KEY) as k:
                i = 0
                while True:
                    try:
                        name, cmd, _t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    items.append((name, str(cmd), label, hive_name, startup_enabled(hive, name)))
        except OSError:
            continue
    return items


def startup_enabled(hive, name) -> bool:
    try:
        with winreg.OpenKey(hive, APPROVED_KEY) as k:
            data, _t = winreg.QueryValueEx(k, name)
            return not (data[0] % 2 == 1)   # odd first byte = disabled
    except OSError:
        return True


def set_startup(hive_name, name, enabled: bool):
    hive = _hive(hive_name)
    key = winreg.CreateKeyEx(hive, APPROVED_KEY, 0, winreg.KEY_SET_VALUE)
    with key:
        flag = b"\x02" if enabled else b"\x03"
        winreg.SetValueEx(key, name, 0, winreg.REG_BINARY, flag + b"\x00" * 11)


# ----------------------------------------------------------------- GUI
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("760x560")
        self.minsize(680, 500)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.dash = ttk.Frame(nb)
        self.clean = ttk.Frame(nb)
        self.start = ttk.Frame(nb)
        nb.add(self.dash, text="  Dashboard  ")
        nb.add(self.clean, text="  Cleaner  ")
        nb.add(self.start, text="  Startup  ")

        self._build_dashboard()
        self._build_cleaner()
        self._build_startup()

        if winreg is None:
            messagebox.showwarning(APP_NAME, "This tool is designed for Windows. "
                                   "Cleaner and Startup features will be limited.")
        self.after(500, self._tick)

    # ---- dashboard
    def _build_dashboard(self):
        f = self.dash
        self.bars = {}
        for i, name in enumerate(("CPU", "Memory", "Disk")):
            ttk.Label(f, text=name, width=8).grid(row=i, column=0, padx=10, pady=10, sticky="w")
            bar = ttk.Progressbar(f, length=420, maximum=100)
            bar.grid(row=i, column=1, pady=10)
            lbl = ttk.Label(f, text="", width=26)
            lbl.grid(row=i, column=2, padx=10)
            self.bars[name] = (bar, lbl)

        ttk.Label(f, text="Programs using the most memory").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=10, pady=(16, 4))
        self.proc_tree = ttk.Treeview(f, columns=("name", "mem"), show="headings", height=9)
        self.proc_tree.heading("name", text="Program")
        self.proc_tree.heading("mem", text="Memory")
        self.proc_tree.column("name", width=420)
        self.proc_tree.column("mem", width=120, anchor="e")
        self.proc_tree.grid(row=4, column=0, columnspan=3, sticky="nsew", padx=10)
        f.rowconfigure(4, weight=1)
        f.columnconfigure(1, weight=1)

    def _tick(self):
        cpu = psutil.cpu_percent()
        mem = psutil.virtual_memory()
        try:
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\"
                                     if os.name == "nt" else "/")
        except Exception:
            disk = None
        self.bars["CPU"][0]["value"] = cpu
        self.bars["CPU"][1]["text"] = f"{cpu:.0f}%"
        self.bars["Memory"][0]["value"] = mem.percent
        self.bars["Memory"][1]["text"] = f"{fmt_size(mem.used)} / {fmt_size(mem.total)}"
        if disk:
            self.bars["Disk"][0]["value"] = disk.percent
            self.bars["Disk"][1]["text"] = f"{fmt_size(disk.used)} / {fmt_size(disk.total)}"

        procs = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                procs[p.info["name"]] = procs.get(p.info["name"], 0) + p.info["memory_info"].rss
            except Exception:
                pass
        self.proc_tree.delete(*self.proc_tree.get_children())
        for name, rss in sorted(procs.items(), key=lambda x: -x[1])[:10]:
            self.proc_tree.insert("", "end", values=(name, fmt_size(rss)))
        self.after(3000, self._tick)

    # ---- cleaner
    def _build_cleaner(self):
        f = self.clean
        ttk.Label(f, text="1. Scan   2. Review what was found   3. Clean the items you tick").pack(
            anchor="w", padx=10, pady=(10, 4))
        cols = ("size", "files")
        self.ctree = ttk.Treeview(f, columns=cols, show="tree headings", height=10,
                                  selectmode="none")
        self.ctree.heading("#0", text="Category")
        self.ctree.heading("size", text="Size")
        self.ctree.heading("files", text="Files")
        self.ctree.column("#0", width=360)
        self.ctree.column("size", width=120, anchor="e")
        self.ctree.column("files", width=100, anchor="e")
        self.ctree.pack(fill="x", padx=10)
        self.ctree.bind("<Button-1>", self._toggle_check)

        self.checked = {}
        self.found = {}
        row = ttk.Frame(f)
        row.pack(fill="x", padx=10, pady=10)
        self.scan_btn = ttk.Button(row, text="Scan", command=self.scan)
        self.scan_btn.pack(side="left")
        self.clean_btn = ttk.Button(row, text="Clean selected", command=self.do_clean,
                                    state="disabled")
        self.clean_btn.pack(side="left", padx=8)
        self.clean_status = ttk.Label(row, text="")
        self.clean_status.pack(side="left", padx=10)

        self.log = tk.Text(f, height=8, state="disabled")
        self.log.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _toggle_check(self, event):
        iid = self.ctree.identify_row(event.y)
        if iid and iid in self.checked:
            self.checked[iid] = not self.checked[iid]
            self._render_row(iid)

    def _render_row(self, iid):
        mark = "[x] " if self.checked[iid] else "[  ] "
        self.ctree.item(iid, text=mark + iid)

    def scan(self):
        self.scan_btn.configure(state="disabled")
        self.clean_btn.configure(state="disabled")
        self.clean_status.configure(text="Scanning...")
        self.ctree.delete(*self.ctree.get_children())
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        results = {}
        for name, paths in CLEAN_TARGETS.items():
            files = collect_files(paths)
            results[name] = (files, sum(file_size(x) for x in files))
        if winreg is not None:
            results[RECYCLE] = ([], recycle_bin_size())
        self.after(0, lambda: self._scan_done(results))

    def _scan_done(self, results):
        self.found = results
        self.checked = {}
        total = 0
        for name, (files, size) in results.items():
            self.checked[name] = True
            total += size
            count = len(files) if name != RECYCLE else "-"
            self.ctree.insert("", "end", iid=name, text=name, values=(fmt_size(size), count))
            self._render_row(name)
        self.clean_status.configure(text=f"Found {fmt_size(total)} that can be removed.")
        self.scan_btn.configure(state="normal")
        self.clean_btn.configure(state="normal" if total else "disabled")

    def do_clean(self):
        chosen = [n for n, on in self.checked.items() if on]
        if not chosen:
            return
        if not messagebox.askyesno(APP_NAME, "Permanently delete the selected items?\n\n"
                                   + "\n".join(chosen)):
            return
        self.clean_btn.configure(state="disabled")
        self.scan_btn.configure(state="disabled")
        threading.Thread(target=self._clean_worker, args=(chosen,), daemon=True).start()

    def _clean_worker(self, chosen):
        freed = skipped = 0
        for name in chosen:
            if name == RECYCLE:
                try:
                    freed += self.found[name][1]
                    empty_recycle_bin()
                    self.after(0, self._log, "Recycle Bin emptied.")
                except Exception as e:
                    self.after(0, self._log, f"Recycle Bin: {e}")
                continue
            removed = 0
            for path in self.found[name][0]:
                size = file_size(path)
                try:
                    os.remove(path)
                    removed += 1
                    freed += size
                except OSError:
                    skipped += 1   # in use or protected - leave it alone
            self.after(0, self._log, f"{name}: removed {removed} files.")
        msg = f"Done. Freed about {fmt_size(freed)}."
        if skipped:
            msg += f" {skipped} files were in use and skipped."
        self.after(0, lambda: (self._log(msg), self.clean_status.configure(text=msg),
                               self.scan_btn.configure(state="normal")))

    # ---- startup
    def _build_startup(self):
        f = self.start
        ttk.Label(f, text="Programs that launch when you sign in. Disabling one does not "
                          "uninstall it.").pack(anchor="w", padx=10, pady=(10, 4))
        cols = ("name", "scope", "status", "cmd")
        self.stree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c, w in zip(cols, (170, 90, 80, 340)):
            self.stree.heading(c, text=c.capitalize())
            self.stree.column(c, width=w)
        self.stree.pack(fill="both", expand=True, padx=10)
        row = ttk.Frame(f)
        row.pack(fill="x", padx=10, pady=10)
        ttk.Button(row, text="Refresh", command=self.refresh_startup).pack(side="left")
        ttk.Button(row, text="Disable", command=lambda: self._set_selected(False)).pack(
            side="left", padx=8)
        ttk.Button(row, text="Enable", command=lambda: self._set_selected(True)).pack(side="left")
        if not is_admin():
            ttk.Label(row, text="Run as administrator to change 'All users' items.").pack(
                side="left", padx=12)
        self.refresh_startup()

    def refresh_startup(self):
        self.stree.delete(*self.stree.get_children())
        self.startup_items = {}
        for i, (name, cmd, scope, hive, enabled) in enumerate(list_startup()):
            iid = str(i)
            self.startup_items[iid] = (name, hive)
            self.stree.insert("", "end", iid=iid,
                              values=(name, scope, "Enabled" if enabled else "Disabled", cmd))

    def _set_selected(self, enabled):
        sel = self.stree.selection()
        if not sel:
            return
        name, hive = self.startup_items[sel[0]]
        try:
            set_startup(hive, name, enabled)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not change this item.\n"
                                 f"Try running {APP_NAME} as administrator.\n\n{e}")
        self.refresh_startup()


if __name__ == "__main__":
    App().mainloop()
