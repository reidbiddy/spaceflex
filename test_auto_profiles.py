"""Headless tests for self-firing profiles: when a profile may fire, and with what.

The dangerous half of this feature is what a profile is allowed to do when nobody clicked
anything, so every fire is recorded and checked for an empty close list and no launch.
The poll logic is driven through the real _watch_poll; the watcher loop runs against a fake
clock and a fake window, because a 4-second sleep and a live process table are not things a
test should wait on.
"""
import threading
import types
import unittest

import spaceflex as sf


class FakeToggle:
    def __init__(self, on=True):
        self.on = on

    def get(self):
        return self.on


class FakeLabel:
    def __init__(self):
        self.text = None

    def configure(self, text=None, **_kw):
        self.text = text


class FakeApp:
    """The state _watch_poll touches; start_boost and notify are recorded, never run."""

    AUTO_PRIORITY_TRIES = sf.App.AUTO_PRIORITY_TRIES

    def __init__(self, profiles, watch=True, access="full"):
        self.profiles = profiles
        self._armed_profiles = types.MethodType(sf.App._armed_profiles, self)
        self._watch_path = sf.App._watch_path      # static, so it takes the path only
        self._generic_watch = sf.App._generic_watch
        sf.App._publish_watch(self)      # the real snapshot, so this fake cannot drift from it
        self.watch_on = FakeToggle(watch)
        self.access = access
        self._auto_seen = {}
        self._auto_primed = False
        self._boost_active = 0
        self._boost_gen = 0
        self._boost_lock = threading.Lock()
        self.prev_plan, self.prev_game_mode, self._gm_saved = None, None, False
        self.journal_id = None
        self._journal_failed = False
        self._boost_done = types.MethodType(sf.App._boost_done, self)
        self._run_worker = types.MethodType(sf.App._run_worker, self)
        self._boost_worker = lambda *a: None
        self.boosts = []
        self.notes = []
        self.start_boost = lambda *a, **kw: self.boosts.append((a, kw))
        self.notify = lambda text: self.notes.append(text)
        self.auto_activate = types.MethodType(sf.App.auto_activate, self)

    def poll(self, names, exes=None):
        sf.App._watch_poll(self, set(names), exes or {})
        return self.boosts

    def fire(self, names=None, exes=None):
        """Prime, then appear, then confirm: the two-poll path to one activation."""
        self.poll(set())
        self.poll(names or {"game.exe"}, exes)
        return self.poll(names or {"game.exe"}, exes)


def profile(**kw):
    pf = {"name": "Test Game", "process": "game.exe", "path": "", "plan": True,
          "gamemode": False, "boost": False, "gpu": False, "auto": True,
          "close": ["chrome.exe", "discord.exe"]}
    pf.update(kw)
    return pf


class SelfFiringTest(unittest.TestCase):
    def test_a_game_already_running_at_startup_never_fires(self):
        app = FakeApp([profile()])
        for _ in range(5):
            self.assertEqual(app.poll({"game.exe"}), [],
                             "a process that predates the app is not a launch we saw")

    def test_a_new_game_fires_once_after_two_polls(self):
        app = FakeApp([profile()])
        app.poll(set())
        self.assertEqual(app.poll({"game.exe"}), [], "one sighting is not enough")
        self.assertEqual(len(app.poll({"game.exe"})), 1)
        self.assertEqual(len(app.poll({"game.exe"})), 1, "a running game must not re-fire")

    def test_a_launcher_that_appears_once_does_not_fire(self):
        app = FakeApp([profile()])
        app.poll(set())
        app.poll({"game.exe"})          # spawned and gone before the next poll
        self.assertEqual(app.poll(set()), [])

    def test_it_fires_again_after_the_game_exits(self):
        app = FakeApp([profile()])
        app.fire()
        app.poll(set())
        app.poll(set())
        app.poll({"game.exe"})
        app.poll({"game.exe"})
        self.assertEqual(len(app.boosts), 2, "a relaunched game is a new session")

    def test_auto_never_closes_apps(self):
        app = FakeApp([profile(close=["chrome.exe", "discord.exe"])])
        app.fire()
        args, _kw = app.boosts[0]
        _plan, _gm, close, _launch, _proc, _gpu = args
        self.assertEqual(close, [], "auto-firing must never close an app with no click")
        self.assertEqual(app.profiles[0]["close"], ["chrome.exe", "discord.exe"],
                         "the profile still remembers what LAUNCH would close")

    def test_auto_never_launches_anything(self):
        app = FakeApp([profile(path=r"C:\Games\Test\game.exe")])
        app.fire()
        args, _kw = app.boosts[0]
        self.assertIsNone(args[3], "a game that crashes on start would be relaunched forever")

    def test_plan_and_game_mode_follow_the_profile(self):
        app = FakeApp([profile(plan=True, gamemode=True)])
        app.fire()
        args, _kw = app.boosts[0]
        self.assertEqual(args[:2], (True, True))

    def test_priority_is_set_only_when_the_profile_asks(self):
        off = FakeApp([profile(boost=False)])
        off.fire()
        self.assertIsNone(off.boosts[0][0][4])
        on = FakeApp([profile(boost=True)])
        on.fire()
        self.assertEqual(on.boosts[0][0][4], "game.exe")

    def test_gpu_is_applied_without_launching_the_game(self):
        app = FakeApp([profile(gpu=True, path=r"C:\Games\Test\game.exe")])
        app.fire(exes={"game.exe": {r"c:\games\test\game.exe"}})
        args, _kw = app.boosts[0]
        self.assertEqual(args[5], r"C:\Games\Test\game.exe")
        self.assertIsNone(args[3])

    def test_a_profile_without_auto_does_not_fire(self):
        app = FakeApp([profile(auto=False)])
        app.poll(set())
        app.poll({"game.exe"})
        self.assertEqual(app.poll({"game.exe"}), [])

    def test_an_expired_licence_does_not_fire(self):
        app = FakeApp([profile()], access="expired")
        app.poll(set())
        app.poll({"game.exe"})
        self.assertEqual(app.poll({"game.exe"}), [])

    def test_the_master_switch_off_does_not_fire(self):
        app = FakeApp([profile()], watch=False)
        app.poll(set())
        app.poll({"game.exe"})
        self.assertEqual(app.poll({"game.exe"}), [])

    def test_another_program_with_the_same_image_name_does_not_fire(self):
        # Minecraft's profile names javaw.exe, which every Java tool also runs as.
        app = FakeApp([profile(process="javaw.exe", path=r"C:\Games\MC\javaw.exe")])
        app.poll(set())
        app.poll({"javaw.exe"}, {"javaw.exe": {r"c:\tools\other\javaw.exe"}})
        self.assertEqual(app.poll({"javaw.exe"}, {"javaw.exe": {r"c:\tools\other\javaw.exe"}}), [])

    def test_a_protected_process_falls_back_to_the_name_and_says_so(self):
        app = FakeApp([profile(path=r"C:\Games\Test\game.exe")])
        app.fire(exes={})                       # nothing readable: no exe confirmed
        self.assertEqual(len(app.boosts), 1, "an unreadable exe must not block the profile")
        self.assertIn("GENERIC NAME", app.notes[0])

    def test_a_path_that_matches_does_not_warn(self):
        app = FakeApp([profile(path=r"C:\Games\Test\game.exe")])
        app.fire(exes={"game.exe": {r"c:\games\test\game.exe"}})
        self.assertNotIn("GENERIC NAME", app.notes[0])

    def test_an_auto_fire_waits_for_a_running_boost(self):
        app = FakeApp([profile()])
        app._boost_active = 1               # a manual ACTIVATE is still applying tweaks
        app.poll(set())
        app.poll({"game.exe"})
        self.assertEqual(app.poll({"game.exe"}), [],
                         "firing here would bump _boost_gen and cut the manual boost short")
        app._boost_active = 0
        app.poll({"game.exe"})
        self.assertEqual(len(app.poll({"game.exe"})), 1,
                         "the sighting must survive the boost, not be thrown away")

    def test_an_auto_fire_resumes_after_the_boost_finishes(self):
        app = FakeApp([profile()])
        app.poll(set())
        app.poll({"game.exe"})
        app._boost_active = 1
        app.poll({"game.exe"})             # deferred, still pending
        app._boost_done()
        app.poll({"game.exe"})
        self.assertEqual(len(app.poll({"game.exe"})), 1)

    def test_two_games_are_not_applied_in_the_same_poll(self):
        app = FakeApp([profile(process="one.exe"), profile(name="Two", process="two.exe")])
        app.poll(set())
        app.poll({"one.exe", "two.exe"})
        self.assertEqual(len(app.poll({"one.exe", "two.exe"})), 1,
                         "two boosts at once would supersede one another")
        app.poll({"one.exe", "two.exe"})
        self.assertEqual(len(app.poll({"one.exe", "two.exe"})), 2,
                         "the second game fires on a later poll, not never")

    def test_a_sighting_cannot_straddle_a_busy_boost(self):
        app = FakeApp([profile()])
        app.poll(set())                 # baseline
        app.poll({"game.exe"})         # seen once
        app._boost_active = 1
        app.poll(set())                 # it exited while the boost ran: that sighting is gone
        app.poll({"game.exe"})          # seen again, once
        app._boost_active = 0
        self.assertEqual(app.poll({"game.exe"}), [],
                         "one count before the pause plus one after is not two consecutive")
        self.assertEqual(len(app.poll({"game.exe"})), 1)

    def test_a_restore_marks_itself_in_flight(self):
        app = FakeApp([profile()])
        app.prev_plan = "guid"
        app.game_status = FakeLabel()
        app.refresh_game_state = lambda: None
        app._restore_worker = lambda *a: None
        saved = sf.log_event
        sf.log_event = lambda *a, **kw: None
        try:
            sf.App.restore(app)
        finally:
            sf.log_event = saved
        self.assertEqual(app._boost_active, 1, "an auto fire must wait for a restore too")

    def test_a_finished_restore_releases_the_count(self):
        app = FakeApp([profile()])
        app._boost_gen = 3
        app._boost_active = 1
        app._boost_lock = threading.Lock()
        app.safe_after = lambda fn: (fn(), True)[1]
        sf.App._restore_worker(app, 2, {"plan": None, "gm": False, "gm_val": None}, None)
        self.assertEqual(app._boost_active, 0,
                         "a restore that a newer boost superseded still releases its count")


class PriorityWaitTest(unittest.TestCase):
    """An auto fire must give the guard back quickly; a LAUNCH may keep waiting."""

    def test_an_auto_fire_asks_for_the_short_wait(self):
        app = FakeApp([profile(boost=True)])
        app.fire()
        _args, kw = app.boosts[0]
        self.assertEqual(kw.get("tries"), sf.App.AUTO_PRIORITY_TRIES,
                         "90 s of retries would defer every other profile")
        self.assertLessEqual(kw["tries"], 5, "the guard has to be free again within seconds")

    def test_the_priority_wait_honours_its_try_limit(self):
        app = FakeApp([profile(boost=True)])
        app.safe_after = lambda fn: (fn(), True)[1]
        app.show_bench = lambda *a: None
        attempts, sleeps = [], []
        saved = (sf.snapshot, sf.set_priority, sf.close_processes, sf.time, sf.log_event)
        sf.snapshot = lambda: {"free": 1, "cpu": 1, "procs": 1}
        sf.set_priority = lambda name: attempts.append(name) or False
        sf.close_processes = lambda names: 0
        sf.time = types.SimpleNamespace(sleep=sleeps.append)
        sf.log_event = lambda *a, **kw: None
        try:
            sf.App._boost(app, 0, False, False, [], None, "game.exe", None, 2)
        finally:
            sf.snapshot, sf.set_priority, sf.close_processes, sf.time, sf.log_event = saved
        self.assertEqual(len(attempts), 2, "the wait must stop at its try limit, not run 45 times")
        self.assertEqual(sleeps, [3, 2], "3 s of bench, then one gap: no sleep after the last try")
        self.assertIn("PRIORITY NOT SET", app.notes[-1])
        self.assertIn("PROTECTED OR NOT READY", app.notes[-1],
                      "'not found' is the wrong thing to say about a game just seen running")

    def test_a_manual_launch_keeps_the_long_wait(self):
        # the real start_boost and launch_profile, so the default is what the worker sees
        app = FakeApp([profile(plan=False, close=[], boost=True)])
        passed = []
        app.start_boost = types.MethodType(sf.App.start_boost, app)
        app._boost_worker = lambda *a: passed.append(a)
        saved = sf.log_event
        sf.log_event = lambda *a, **kw: None
        try:
            types.MethodType(sf.App.launch_profile, app)(app.profiles[0])
        finally:
            sf.log_event = saved
        for _ in range(100):                 # the worker runs on its own thread
            if passed:
                break
            threading.Event().wait(0.01)
        self.assertTrue(passed, "LAUNCH never started a worker")
        self.assertEqual(passed[0][-1], 45,
                         "LAUNCH waits the full 45 tries for a game that is still starting")
        self.assertEqual(passed[0][1:4], (False, False, []),
                         "LAUNCH still passes plan, game mode and its close list")


class BoostCounterTest(unittest.TestCase):
    def test_start_boost_marks_a_boost_as_running(self):
        app = FakeApp([profile()])
        saved = sf.log_event
        sf.log_event = lambda *a, **kw: None       # the real one writes the user's log file
        try:
            sf.App.start_boost(app, False, False, [], None, None, None)
        finally:
            sf.log_event = saved
        self.assertEqual(app._boost_active, 1,
                         "the guard is useless unless start_boost counts itself")

    def test_each_finished_boost_releases_one_count(self):
        app = FakeApp([profile()])
        app._boost_active = 2               # two overlapping activations
        sf.App._boost_done(app)
        self.assertEqual(app._boost_active, 1, "one still running")
        sf.App._boost_done(app)
        self.assertEqual(app._boost_active, 0)
        sf.App._boost_done(app)             # a stray late finish must not go negative
        self.assertEqual(app._boost_active, 0)


class WatchLoopTest(unittest.TestCase):
    """Drives the real watch_games loop with a fake clock and a fake window."""

    class LoopApp:
        AUTO_POLL = 4.0

        def __init__(self, watch, iterations, results=None):
            self._watch = watch
            self._iterations = iterations
            self._results = list(results or [])
            self._reads = 0
            self.sleeps = []
            self.polls = []
            self.dispatched = []
            self.decided = []
            self.safe_result = True
            self.raises = 0

        @property
        def _closing(self):
            self._reads += 1
            return self._reads > self._iterations

        def _poll_names(self, wanted, need_exe):
            self.polls.append((wanted, need_exe))
            if self.raises:
                self.raises -= 1
                raise RuntimeError("psutil blew up")
            return self._results.pop(0) if self._results else ({}, {})

        def safe_after(self, func):
            self.dispatched.append(func)
            return self.safe_result

        def _watch_poll(self, found, exes):
            self.decided.append((found, exes))

    def run_loop(self, app):
        saved = sf.time
        sf.time = types.SimpleNamespace(sleep=app.sleeps.append)
        try:
            sf.App.watch_games(app)
        finally:
            sf.time = saved

    def test_nothing_armed_means_no_process_walk(self):
        app = self.LoopApp((), iterations=3)
        self.run_loop(app)
        self.assertEqual(app.polls, [], "an unarmed watcher must not touch psutil")
        self.assertEqual(app.sleeps, [4.0, 4.0, 4.0])

    def test_a_poll_hands_its_result_to_the_decision(self):
        app = self.LoopApp((("game.exe", ""),), iterations=1,
                           results=[({"game.exe"}, {"game.exe": {r"c:\g.exe"}})])
        self.run_loop(app)
        self.assertEqual(app.polls, [({"game.exe"}, set())])
        self.assertEqual(len(app.dispatched), 1, "the decision runs through safe_after")
        app.dispatched[0]()
        self.assertEqual(app.decided, [({"game.exe"}, {"game.exe": {r"c:\g.exe"}})])

    def test_only_profiles_with_a_path_ask_for_an_exe(self):
        app = self.LoopApp((("game.exe", ""), ("javaw.exe", r"c:\mc\javaw.exe")),
                           iterations=1)
        self.run_loop(app)
        self.assertEqual(app.polls, [({"game.exe", "javaw.exe"}, {"javaw.exe"})])

    def test_a_dead_window_ends_the_thread(self):
        app = self.LoopApp((("game.exe", ""),), iterations=5)
        app.safe_result = False
        self.run_loop(app)
        self.assertEqual(len(app.polls), 1, "a gone window must stop polling, not spin on")

    def test_one_bad_walk_does_not_end_auto_mode(self):
        app = self.LoopApp((("game.exe", ""),), iterations=2, results=[({}, {})])
        app.raises = 1
        self.run_loop(app)
        self.assertEqual(len(app.polls), 2, "a psutil error must not kill the session")
        self.assertEqual(len(app.dispatched), 1)


class PublishWatchTest(unittest.TestCase):
    def test_snapshot_holds_only_armed_profiles_lowercased(self):
        app = types.SimpleNamespace(profiles=[
            {"name": "A", "process": "Game.EXE", "path": r"C:\Games\game.exe", "auto": True},
            {"name": "B", "process": "other.exe", "path": "", "auto": False},
            {"name": "C", "process": "   ", "path": "", "auto": True},
            {"name": "D", "process": "NoPath.exe", "auto": True},
        ])
        app._armed_profiles = types.MethodType(sf.App._armed_profiles, app)
        app._watch_path = sf.App._watch_path      # static, so it takes the path only
        sf.App._publish_watch(app)
        self.assertEqual(app._watch, (("game.exe", r"c:\games\game.exe"), ("nopath.exe", "")),
                         "unarmed, blank and path-less profiles are handled exactly once")


class PollNamesTest(unittest.TestCase):
    class FakeError(Exception):
        pass

    class FakeProcess:
        def __init__(self, pid, name, exe=None, error=None):
            self.pid = pid
            self.info = {"name": name}
            self._exe, self._error, self.exe_read = exe, error, False

        def exe(self):
            self.exe_read = True
            if self._error:
                raise self._error
            return self._exe

    def run_poll(self, processes, wanted, need_exe):
        by_pid = {p.pid: p for p in processes}
        saved = sf.psutil
        sf.psutil = types.SimpleNamespace(
            process_iter=lambda attrs=None: list(processes),
            Process=lambda pid: by_pid[pid],
            Error=self.FakeError)
        try:
            return sf.App._poll_names(wanted, need_exe)
        finally:
            sf.psutil = saved

    def test_only_image_names_are_read_for_unwanted_processes(self):
        game = self.FakeProcess(10, "game.exe", r"C:\Games\Test\game.exe")
        other = self.FakeProcess(11, "notepad.exe", r"C:\Windows\notepad.exe")
        found, exes = self.run_poll([game, other], {"game.exe"}, {"game.exe"})
        self.assertEqual(found, {"game.exe"})
        self.assertEqual(exes, {"game.exe": {r"c:\games\test\game.exe"}})
        self.assertFalse(other.exe_read, "an unrelated process must not be opened for its exe")

    def test_exe_is_read_only_for_names_that_need_it(self):
        name_only = self.FakeProcess(12, "game.exe", r"C:\Games\Test\game.exe")
        found, exes = self.run_poll([name_only], {"game.exe"}, set())
        self.assertEqual(found, {"game.exe"})
        self.assertEqual(exes, {})
        self.assertFalse(name_only.exe_read, "a profile without a path needs no exe read")

    def test_a_protected_process_is_skipped_not_raised(self):
        locked = self.FakeProcess(13, "game.exe", error=self.FakeError())
        found, exes = self.run_poll([locked], {"game.exe"}, {"game.exe"})
        self.assertEqual(found, {"game.exe"})
        self.assertEqual(exes, {})


class WatchSnapshotTest(unittest.TestCase):
    """What the watcher is allowed to treat as identity, and which profile fires."""

    def test_a_shortcut_in_launch_is_not_used_as_an_image_name(self):
        app = FakeApp([profile(path=r"C:\Games\My Game.lnk")])
        self.assertEqual(app._watch, (("game.exe", ""),),
                         "a .lnk can never equal an image name, so it must not gate AUTO")

    def test_an_exe_in_launch_is_kept_as_the_discriminator(self):
        app = FakeApp([profile(path=r"C:\Games\game.exe")])
        self.assertEqual(app._watch, (("game.exe", r"c:\games\game.exe"),))

    def test_an_auto_profile_with_a_shortcut_still_fires(self):
        app = FakeApp([profile(path=r"C:\Games\My Game.lnk")])
        self.assertEqual(len(app.fire()), 1,
                         "a shortcut in LAUNCH used to match the profile away every poll")

    def test_a_quoted_exe_keeps_its_discriminator(self):
        app = FakeApp([profile(path='"C:\\Games\\game.exe"')])
        self.assertEqual(app._watch, (("game.exe", r"c:\games\game.exe"),),
                         "a pasted quoted path must not silently lose the exe guard")

    def test_a_shortcut_on_a_generic_image_name_still_warns(self):
        app = FakeApp([profile(process="javaw.exe", path=r"C:\Games\Minecraft.lnk")])
        self.assertEqual(len(app.fire({"javaw.exe"})), 1)
        self.assertIn("GENERIC NAME", app.notes[0],
                      "javaw.exe is every Java tool; AUTO must not claim it is confirmed")

    def test_a_shortcut_on_a_specific_name_stays_quiet(self):
        app = FakeApp([profile(path=r"C:\Games\My Game.lnk")])
        app.fire()
        self.assertNotIn("GENERIC NAME", app.notes[0])

    def test_a_shortcut_cannot_remove_another_profiles_exe_guard(self):
        app = FakeApp([profile(name="Guarded", path=r"C:\Games\game.exe"),
                       profile(name="Link", path=r"C:\Games\game.lnk")])
        for _ in range(3):
            app.poll({"game.exe"}, {"game.exe": {r"c:\somewhere\else.exe"}})
        self.assertEqual(app.boosts, [],
                         "an empty hint must not win the name map and let the guarded fire")

    def test_the_profile_whose_exe_matched_wins_over_one_that_did_not(self):
        app = FakeApp([profile(name="Launcher", path=""),
                       profile(name="Real", path=r"C:\Games\game.exe")])
        app.poll(set())
        app.poll({"game.exe"}, {"game.exe": {r"c:\games\game.exe"}})
        app.poll({"game.exe"}, {"game.exe": {r"c:\games\game.exe"}})
        self.assertEqual(len(app.boosts), 1, "one fire, not one per profile")
        self.assertTrue(app.notes and "REAL STARTED" in app.notes[0],
                        "the profile whose own .exe matched must be the one applied")


if __name__ == "__main__":
    unittest.main(verbosity=2)
