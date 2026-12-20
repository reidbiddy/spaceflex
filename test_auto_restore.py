"""Headless checks for opt-in restore when an auto-applied game exits.

Uses the real _watch_poll / auto_activate / session bookkeeping methods on a stand-in;
start_boost and restore are recorded instead of touching the real power plan or registry.
"""
import threading
import types
import unittest
from unittest import mock

import spaceflex as sf
from test_support import GUID_BALANCED, JournalBase, restore_calls


class FakeToggle:
    def __init__(self, on=True):
        self.on = on

    def get(self):
        return self.on


class FakeEntry:
    def __init__(self, text=""):
        self.text = text

    def get(self):
        return self.text

    def delete(self, *_a):
        self.text = ""

    def insert(self, _i, text):
        self.text = text


class FakeLabel:
    def __init__(self):
        self.text = ""

    def configure(self, text=None, **_kw):
        if text is not None:
            self.text = text


class FakeApp:
    AUTO_PRIORITY_TRIES = sf.App.AUTO_PRIORITY_TRIES

    def __init__(self, profiles, watch=True, access="licensed"):
        self.profiles = profiles
        self.watch_on = FakeToggle(watch)
        self.access = access
        self._watch = ()
        self._auto_seen = {}
        self._auto_primed = False
        self._auto_sessions = []
        self._auto_restore_pending = False
        self._auto_restore_label = ""
        self._boost_active = 0
        self._boost_gen = 0
        self._boost_lock = threading.Lock()
        self.prev_plan, self.prev_game_mode, self._gm_saved = None, None, False
        self.journal_id = None
        self._journal_failed = False
        self.boosts, self.restores, self.notes = [], [], []
        for name in ("_armed_profiles", "_publish_watch", "_watch_poll",
                     "_watch_sessions_running", "_watch_schedule_restore",
                     "_watch_restore_exited", "_boost_done", "auto_activate"):
            setattr(self, name, types.MethodType(getattr(sf.App, name), self))
        self._watch_path = sf.App._watch_path
        self._generic_watch = sf.App._generic_watch
        sf.App._publish_watch(self)

    def start_boost(self, plan, gm, close, launch, proc, gpu, tries=45):
        self.boosts.append({"plan": plan, "gm": gm, "close": close, "launch": launch,
                            "proc": proc, "gpu": gpu})
        if plan and not self.prev_plan:
            self.prev_plan = "381b4222-f694-41f0-9685-ff5bb260df2e"
        if gm and not self._gm_saved:
            self.prev_game_mode = False
            self._gm_saved = True

    def restore(self):
        self.restores.append((self.prev_plan, self._gm_saved))
        self.prev_plan, self.prev_game_mode, self._gm_saved = None, None, False

    def notify(self, text):
        self.notes.append(text)

    def poll(self, names, exes=None):
        sf.App._watch_poll(self, set(names), exes or {})
        return self.boosts

    def fire(self, names, exes=None):
        self.poll(set())                      # baseline
        self.poll(names, exes)
        return self.poll(names, exes)


def profile(**kw):
    pf = {"name": "Notepad", "process": "notepad.exe", "path": "",
          "plan": True, "gamemode": False, "boost": False, "gpu": False,
          "auto": True, "restore": True, "close": []}
    pf.update(kw)
    return pf


class AutoRestoreTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sf, "log_event", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def test_notepad_auto_and_restore_fires_then_restores_on_exit(self):
        app = FakeApp([profile()])
        self.assertEqual(len(app.fire({"notepad.exe"})), 1)
        self.assertEqual(len(app._auto_sessions), 1)
        self.assertEqual(app._auto_sessions[0]["process"], "notepad.exe")
        self.assertIn(("notepad.exe", ""), app._watch)
        self.assertEqual(app.restores, [], "must not restore while the game is still open")
        app.poll(set())
        self.assertEqual(len(app.restores), 1)
        self.assertEqual(app._auto_sessions, [])
        self.assertTrue(any("NOTEPAD EXITED - RESTORING PROFILE" in n
                            for n in app.notes), app.notes)
        app.poll(set())
        self.assertEqual(len(app.restores), 1, "one exit restores once")
        # a relaunched game starts a fresh session and restores again on its exit
        app.poll({"notepad.exe"})
        app.poll({"notepad.exe"})
        self.assertEqual(len(app.boosts), 2)
        app.poll(set())
        self.assertEqual(len(app.restores), 2)

    def test_exit_during_an_in_flight_boost_waits_until_it_finishes(self):
        app = FakeApp([profile()])
        app.fire({"notepad.exe"})
        app._boost_active = 1
        app.poll(set())
        self.assertEqual(app.restores, [])
        self.assertTrue(app._auto_restore_pending)
        sf.App._boost_done(app)
        self.assertEqual(len(app.restores), 1)
        self.assertFalse(app._auto_restore_pending)
        self.assertEqual(app._boost_active, 0)

    def test_restore_waits_for_the_last_of_two_auto_games(self):
        app = FakeApp([profile(name="One", process="one.exe", restore=True),
                       profile(name="Two", process="two.exe", restore=True)])
        app.poll(set())
        names = {"one.exe", "two.exe"}
        for _ in range(4):                    # one fires, then the other on a later poll
            app.poll(names)
        self.assertEqual(len(app.boosts), 2)
        self.assertEqual(len(app._auto_sessions), 2)
        app.poll({"two.exe"})
        self.assertEqual(len(app._auto_sessions), 1)
        self.assertEqual(app.restores, [], "the second game is still running")
        app.poll(set())
        self.assertEqual(len(app._auto_sessions), 0)
        self.assertEqual(len(app.restores), 1)

    def test_profile_without_restore_opt_in_leaves_changes_alone(self):
        app = FakeApp([profile(restore=False)])
        app.fire({"notepad.exe"})
        app.poll(set())
        self.assertEqual(app.restores, [])
        self.assertEqual(app._auto_sessions, [])
        self.assertFalse(any("EXITED" in n for n in app.notes))

    def test_profile_with_nothing_to_restore_does_not_open_a_session(self):
        app = FakeApp([profile(plan=False, gamemode=False, restore=True)])
        app.fire({"notepad.exe"})
        app.poll(set())
        self.assertEqual(app.restores, [])
        self.assertEqual(app._auto_sessions, [])

    def test_manual_restore_before_exit_does_not_restore_twice(self):
        app = FakeApp([profile()])
        app.fire({"notepad.exe"})
        app.restore()                         # the user clicked RESTORE
        self.assertEqual(len(app.restores), 1)
        app.poll(set())
        self.assertEqual(len(app.restores), 1)
        self.assertFalse(any("EXITED" in n for n in app.notes))

    def test_session_keeps_a_deleted_profile_watched_until_the_game_exits(self):
        app = FakeApp([profile(process="game.exe", path=r"C:\Games\Test\game.exe")])
        exes = {"game.exe": {r"c:\games\test\game.exe"}}
        app.fire({"game.exe"}, exes)
        self.assertEqual(app._auto_sessions[0]["path"], r"c:\games\test\game.exe")
        app.profiles.clear()                  # profile deleted while the game runs
        app._publish_watch()
        self.assertEqual(app._watch, (("game.exe", r"c:\games\test\game.exe"),),
                         "the exit watcher must not depend on the profile still existing")
        app.poll(set(), exes)
        self.assertEqual(len(app.restores), 1)

    def test_another_program_with_the_same_name_ends_the_session(self):
        app = FakeApp([profile(process="javaw.exe", path=r"C:\Games\MC\javaw.exe")])
        app.fire({"javaw.exe"}, {"javaw.exe": {r"c:\games\mc\javaw.exe"}})
        app.poll({"javaw.exe"}, {"javaw.exe": {r"c:\tools\other\javaw.exe"}})
        self.assertEqual(len(app.restores), 1,
                         "a different javaw.exe means the profiled game exited")
        app.poll({"javaw.exe"}, {"javaw.exe": {r"c:\tools\other\javaw.exe"}})
        self.assertEqual(len(app.restores), 1)

    def test_restore_badge_requires_auto_and_restore(self):
        # the saved shape is what render_profiles keys the badge on
        saved = {}
        app = types.SimpleNamespace(
            profiles=[], pf_name=FakeEntry("Notepad"), pf_proc=FakeEntry("notepad.exe"),
            pf_path=FakeEntry(""), pf_gpu=FakeToggle(False), pf_plan=FakeToggle(True),
            pf_gm=FakeToggle(False), pf_boost=FakeToggle(False), pf_auto=FakeToggle(True),
            pf_restore=FakeToggle(True), pf_close={},
            render_profiles=lambda: None)
        with mock.patch.object(sf, "save_profiles",
                               lambda profiles: saved.update({"profiles": profiles})):
            sf.App.save_profile(app)
        self.assertTrue(saved["profiles"][0]["restore"])
        self.assertTrue(saved["profiles"][0]["auto"])


class AutoRestoreJournalTest(JournalBase):
    """Runs the real start_boost/restore/_restore_worker path against the real journal."""

    def setUp(self):
        super().setUp()
        app = self.app
        app.profiles = [profile(plan=True, gamemode=True, restore=True)]
        app.watch_on = FakeToggle(True)
        app.access = "licensed"
        app._watch = ()
        app._auto_seen = {}
        app._auto_primed = False
        app._auto_sessions = []
        app._auto_restore_pending = False
        app._auto_restore_label = ""
        sf.App._publish_watch(app)

    def poll(self, names):
        sf.App._watch_poll(self.app, set(names), {})

    def fire_notepad(self):
        self.poll(set())                      # baseline
        self.poll({"notepad.exe"})
        self.poll({"notepad.exe"})

    def test_notepad_auto_restore_creates_and_clears_the_journal(self):
        app = self.app
        self.fire_notepad()
        entries = self.journal()
        self.assertEqual(len(entries), 1, "auto apply must record its first state")
        self.assertEqual({i["kind"] for i in entries[0]["items"]},
                         {"power_plan", "game_mode"})
        self.assertEqual(len(app._auto_sessions), 1)
        self.assertTrue(any("NOTEPAD STARTED - APPLYING PROFILE" in n for n in app.notes))
        with restore_calls(plan_ok=True, gm_ok=True) as calls:
            self.poll(set())
        self.assertEqual(calls, [("powercfg", "/setactive", GUID_BALANCED),
                                 ("game_mode", False)])
        self.assertEqual(self.journal(), [], "a completed restore must clear the journal")
        self.assertEqual(app._auto_sessions, [])
        self.assertTrue(any("RESTORED POWER PLAN   |   RESTORED GAME MODE" in n
                            for n in app.notes), app.notes)

    def test_partial_restore_failure_keeps_the_unrestored_item(self):
        app = self.app
        self.fire_notepad()
        with restore_calls(plan_ok=True, gm_ok=False) as calls:
            self.poll(set())
        self.assertEqual(len(calls), 2)
        entries = self.journal()
        self.assertEqual(len(entries), 1, "failed restore must stay on offer")
        self.assertEqual([i["kind"] for i in entries[0]["items"]], ["game_mode"])
        self.assertTrue(any("COULD NOT RESTORE GAME MODE" in n for n in app.notes),
                        app.notes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
