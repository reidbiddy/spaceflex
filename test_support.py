"""Shared, headless stand-ins for the journal and crash-recovery tests.

Nothing real is touched: every config path is redirected into a temp dir, the power plan and
Game Mode writes are faked, threads run inline, and sleep() never waits. The App methods
under test are the real ones, reached through FakeApp, which skips CTk.__init__ so no window
ever exists.
"""
import os
import shutil
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

import spaceflex as sf

GUID_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"


class NoSleepTime:
    """The real time module minus sleep(), so tests never wait but time.strftime still works."""

    def __init__(self, real):
        self._real = real

    def sleep(self, _seconds):
        pass

    def __getattr__(self, name):
        return getattr(self._real, name)


class InlineThread:
    """Thread stand-in: start() runs the worker on this thread, in order."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}
        self.daemon = daemon

    def start(self):
        self.target(*self.args, **self.kwargs)


class InlineThreading:
    """The real threading module with Thread replaced; every other name is the real one."""

    def __init__(self, real):
        self._real = real

    def Thread(self, *args, **kwargs):
        return InlineThread(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


class FakeLabel:
    """Keeps the text each configure() sets, so intermediate states stay observable."""

    def __init__(self):
        self.text = ""
        self.history = []

    def configure(self, **kw):
        if "text" in kw:
            self.text = kw["text"]
            self.history.append(self.text)


class FakeApp(sf.App):
    """The real App methods on a stand-in with no Tk window behind it.

    __init__ deliberately skips CTk.__init__, so nothing is created: the tests call the
    actual start_boost/_boost/_restore_worker/restore/undo_last_session source, not a copy
    of its logic. The attributes set here are the state those methods read.
    """

    def __init__(self):
        self.prev_plan = None
        self.prev_game_mode = None
        self._gm_saved = False
        self._boost_gen = 0
        self._boost_active = 0
        self.journal_id = None
        self._journal_failed = False
        self._boost_lock = threading.RLock()
        self.game_status = FakeLabel()
        self.undo_lbl = FakeLabel()
        self.undo_entry = None
        self.notes = []
        self.badges = []
        self.bench = []

    def __getattr__(self, name):
        # without CTk.__init__ a missing attribute would be looked up through tkinter and
        # recurse; fail with the attribute's own name instead
        raise AttributeError(name)

    def safe_after(self, func):
        func()
        return True

    def notify(self, text):
        self.notes.append(text)

    def undo_badge(self, entry, text="UNDO INCOMPLETE - CLICK TO RETRY"):
        # the real method keeps undo_entry and the label in step, which a click reads
        sf.App.undo_badge(self, entry, text)
        self.badges.append(entry)

    def show_bench(self, before, after):
        self.bench.append((before, after))

    def refresh_apps(self):
        pass

    def refresh_game_state(self):
        pass


@contextmanager
def restore_calls(plan_ok=True, gm_ok=True):
    """Patch the two RESTORE writes and record each call, in order, as a tuple."""
    calls = []

    def powercfg(*args):
        calls.append(("powercfg",) + args)
        return SimpleNamespace(returncode=0 if plan_ok else 1)

    def game_mode(value):
        calls.append(("game_mode", value))
        return gm_ok

    with mock.patch.object(sf, "powercfg", powercfg), \
            mock.patch.object(sf, "set_windows_game_mode", game_mode):
        yield calls


class JournalBase(unittest.TestCase):
    """Fakes the machine, and points every config file this code writes at a temp dir."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_journal_")
        self.app = FakeApp()
        self.changes = []
        self.ids = iter(range(1000, 100_000))       # deterministic, never colliding

        def fake_plan():
            self.changes.append("plan")
            return True

        def fake_gm(on):
            self.changes.append(("game_mode", on))
            return True

        patches = [
            mock.patch.object(sf, "threading", InlineThreading(threading)),
            mock.patch.object(sf, "time", NoSleepTime(time)),
            mock.patch.object(sf, "random",
                              SimpleNamespace(randint=lambda a, b: next(self.ids))),
            mock.patch.object(sf, "CONFIG_DIR", self.dir),
            mock.patch.object(sf, "JOURNAL_FILE", os.path.join(self.dir, "journal.json")),
            mock.patch.object(sf, "PROFILE_FILE", os.path.join(self.dir, "profiles.json")),
            mock.patch.object(sf, "snapshot",
                              lambda: {"free": 1, "cpu": 0.0, "procs": 1}),
            mock.patch.object(sf, "active_power_plan", lambda: (GUID_BALANCED, "Balanced")),
            mock.patch.object(sf, "game_mode_state", lambda: False),
            mock.patch.object(sf, "set_high_performance", fake_plan),
            mock.patch.object(sf, "set_windows_game_mode", fake_gm),
            mock.patch.object(sf, "close_processes", lambda names: 0),
            mock.patch.object(sf, "powercfg",
                              lambda *args: SimpleNamespace(returncode=0)),
        ]
        for name, leaf in (("LOG_FILE", "spaceflex.log"), ("SETTINGS_FILE", "settings.json")):
            if hasattr(sf, name):
                patches.append(mock.patch.object(sf, name, os.path.join(self.dir, leaf)))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def journal(self):
        return sf.load_journal()