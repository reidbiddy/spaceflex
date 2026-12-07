"""Headless checks for the undo journal and the ACTIVATE/RESTORE ordering.

Nothing real is touched: powercfg, the Game Mode registry write, the process scan and the
3 s measurement are all faked, the journal is pointed at a temp file, and the App methods run
against a stand-in object, so no window is created. `threading.Thread` is replaced with one
that runs its worker immediately, which makes the ordering assertions exact rather than racy.
"""
import os
import shutil
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import spaceflex as sf

GUID_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"


class InlineThread:
    """Thread stand-in: start() runs the worker on this thread, in order."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}
        self.daemon = daemon

    def start(self):
        self.target(*self.args, **self.kwargs)


class NoSleepTime:
    """The real time module minus sleep(), so tests never wait but time.strftime still works."""

    def __init__(self, real):
        self._real = real

    def sleep(self, _seconds):
        pass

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
    actual start_boost/_boost/_restore_worker/restore source, not a copy of its logic.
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
            mock.patch.object(sf, "threading", SimpleNamespace(Thread=InlineThread)),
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


class IsolationTest(JournalBase):
    def test_every_config_file_points_into_the_temp_dir(self):
        self.assertTrue(sf.CONFIG_DIR.startswith(self.dir))
        for name in ("JOURNAL_FILE", "PROFILE_FILE", "LOG_FILE", "SETTINGS_FILE"):
            path = getattr(sf, name, None)
            if path:
                self.assertTrue(path.startswith(self.dir), f"{name} escapes: {path}")

    def test_logging_works_and_writes_only_inside_the_temp_dir(self):
        if not hasattr(sf, "log_event"):
            self.skipTest("this build has no local log")
        sf.log_event("isolation probe")
        self.assertTrue(sf.LOG_FILE.startswith(self.dir))
        with open(sf.LOG_FILE, encoding="utf-8") as f:
            self.assertIn("isolation probe", f.read())


class JournalOrderTest(JournalBase):
    def test_the_record_is_on_disk_before_the_first_change(self):
        seen = []
        real_plan = sf.set_high_performance
        real_gm = sf.set_windows_game_mode

        def plan():
            seen.append(self.journal())
            return real_plan()

        def gm(on):
            seen.append(self.journal())
            return real_gm(on)

        with mock.patch.object(sf, "set_high_performance", plan), \
                mock.patch.object(sf, "set_windows_game_mode", gm):
            self.app.start_boost(plan=True, gm=True, close=set())

        self.assertEqual(len(seen), 2)
        for at_change in seen:                      # both writes already had a full record
            self.assertEqual(len(at_change), 1)
            items = at_change[0]["items"]
            self.assertEqual([i["kind"] for i in items], ["power_plan", "game_mode"])
            self.assertEqual(items[0]["was"], GUID_BALANCED)
            self.assertIs(items[1]["was"], False)
        self.assertTrue(self.app.journal_id)
        self.assertFalse(self.app._journal_failed)
        self.assertEqual(len(self.journal()), 1)    # kept for RESTORE
        self.assertIn("POWER PLAN OK", self.app.notes[-1])

    def test_nothing_selected_writes_no_record_and_no_change(self):
        self.app.start_boost(plan=False, gm=False, close=set())
        self.assertEqual(self.journal(), [])
        self.assertEqual(self.app.notes, ["NOTHING SELECTED"])
        self.assertEqual(self.changes, [])


class PartialRestoreTest(JournalBase):
    def test_only_restored_items_leave_the_record(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                   {"kind": "game_mode", "was": False, "to": True}])
        self.assertTrue(entry_id)
        self.app._boost_gen = 5
        with mock.patch.object(sf, "set_windows_game_mode", lambda v: False):
            self.app._restore_worker(5, {"plan": GUID_BALANCED, "gm": True, "gm_val": False},
                                     entry_id)

        self.assertEqual(self.app.notes[-1],
                         "RESTORED POWER PLAN   |   COULD NOT RESTORE GAME MODE")
        entries = self.journal()
        self.assertEqual(len(entries), 1)
        self.assertEqual([i["kind"] for i in entries[0]["items"]], ["game_mode"])
        self.assertEqual([i["kind"] for i in self.app.badges[-1]["items"]], ["game_mode"])

        # retrying finishes the leftover item and clears the record and the offer
        with mock.patch.object(sf, "set_windows_game_mode", lambda v: True):
            self.app._restore_worker(5, {"plan": None, "gm": True, "gm_val": False}, entry_id)
        self.assertEqual(self.journal(), [])
        self.assertIsNone(self.app.badges[-1])
        self.assertEqual(self.app.notes[-1], "RESTORED GAME MODE")

    def test_a_restore_with_no_record_still_reports_and_changes_nothing(self):
        self.app._restore_worker(0, {"plan": GUID_BALANCED, "gm": False, "gm_val": None}, None)
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN")
        self.assertEqual(self.journal(), [])


class RestoreCancelTest(JournalBase):
    def test_a_superseded_boost_applies_nothing(self):
        self.app._boost_gen = 3                     # RESTORE already bumped past this boost
        self.app._boost(2, True, True, set(), None, None, None)
        self.assertEqual(self.changes, [])
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.app.bench, [])

    def test_restore_during_the_measure_stops_the_report_and_launch(self):
        def sleep(_seconds):
            self.app._boost_gen += 1                # exactly what RESTORE does mid-boost

        with mock.patch.object(sf.time, "sleep", sleep):
            self.app._boost(self.app._boost_gen, True, True, set(), r"C:\game.exe",
                            None, None)

        self.assertEqual(self.changes, ["plan", ("game_mode", True)])
        # the applied tweaks stay applied, but the cancelled boost reports nothing and the
        # game is never launched over the top of the restore
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.app.bench, [])

    def test_restore_bumps_the_generation_and_clears_what_a_boost_took(self):
        self.app.prev_plan = GUID_BALANCED
        self.app.prev_game_mode = False
        self.app._gm_saved = True
        self.app.journal_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                              {"kind": "game_mode", "was": False, "to": True}])
        in_flight = self.app._boost_gen
        self.app.restore()

        self.assertGreater(self.app._boost_gen, in_flight)
        self.assertEqual(self.app.game_status.text, "RESTORING...")
        self.assertIsNone(self.app.prev_plan)
        self.assertFalse(self.app._gm_saved)
        self.assertIsNone(self.app.journal_id)
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN   |   RESTORED GAME MODE")
        self.assertEqual(self.journal(), [])

        # a boost that was already in flight keeps its old generation and must not re-apply
        self.changes.clear()
        self.app._boost(in_flight, True, True, set(), None, None, None)
        self.assertEqual(self.changes, [])

    def test_restore_with_nothing_to_undo_only_reports(self):
        self.app.restore()
        self.assertEqual(self.app.game_status.text, "NOTHING TO RESTORE")
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.journal(), [])


if __name__ == "__main__":
    unittest.main()
