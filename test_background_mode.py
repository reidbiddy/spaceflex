"""Headless checks for background mode: autostart, tray close behavior and hidden firing.

No real registry writes, tray window, or process changes: the App methods run on small
stand-ins and the Win32 tray class is never created here.
"""
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

import spaceflex as sf
from test_auto_profiles import FakeApp as AutoFake, profile


class FakeToggle:
    def __init__(self, on=False):
        self.on = on
        self.state = "normal"

    def get(self):
        return self.on

    def set_state(self, on):
        self.on = bool(on)

    def configure(self, **kw):
        if "state" in kw:
            self.state = kw["state"]


class FakeLabel:
    def __init__(self):
        self.text = None
        self.color = None

    def configure(self, **kw):
        if "text" in kw:
            self.text = kw["text"]
        if "text_color" in kw:
            self.color = kw["text_color"]


class AutostartTest(unittest.TestCase):
    def test_enabled_reads_the_legacy_run_value(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        queried = []
        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER=object(),
            OpenKey=lambda *a, **k: Key(),
            QueryValueEx=lambda k, name: queried.append(name) or ("cmd", 1),
        )
        with mock.patch.object(sf, "winreg", fake):
            self.assertTrue(sf.autostart_enabled())
        self.assertEqual(queried, ["SpaceFlex"])

    def test_missing_run_value_is_false_and_never_raises(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def missing(*a, **k):
            raise OSError("not found")

        fake = types.SimpleNamespace(HKEY_CURRENT_USER=object(), OpenKey=lambda *a, **k: Key(),
                                     QueryValueEx=missing)
        with mock.patch.object(sf, "winreg", fake):
            self.assertFalse(sf.autostart_enabled())
        with mock.patch.object(sf, "winreg", None):
            self.assertFalse(sf.autostart_enabled())

    def test_command_starts_with_the_legacy_minimized_flag(self):
        self.assertIn("--minimized", sf.autostart_command())

    def test_enabling_also_reenables_startup_approved(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER=object(), KEY_SET_VALUE=1, REG_SZ=1,
            OpenKey=lambda *a, **k: Key(), SetValueEx=lambda *a: None,
            DeleteValue=lambda *a: None)
        approved = []
        with mock.patch.object(sf, "winreg", fake), \
                mock.patch.object(sf, "set_startup",
                                  lambda hn, name, on: approved.append((hn, name, on))):
            self.assertTrue(sf.write_autostart(True))
            self.assertTrue(sf.write_autostart(False))
        self.assertEqual(approved, [("HKEY_CURRENT_USER", "SpaceFlex", True)])


class CloseBehaviorTest(unittest.TestCase):
    class App:
        def __init__(self, tray_on=True):
            self._tray_on, self._quitting = tray_on, False
            self.hidden = self.exited = 0

        def tray_enabled(self):
            return self._tray_on

        def start_tray(self):
            return self._tray_on

        def hide_to_tray(self):
            self.hidden += 1

        def _exit_app(self):
            self.exited += 1

    def test_close_hides_to_tray_when_enabled(self):
        app = self.App(True)
        sf.App.on_close(app)
        self.assertEqual((app.hidden, app.exited), (1, 0))

    def test_close_exits_when_tray_is_off_or_quitting(self):
        app = self.App(False)
        sf.App.on_close(app)
        self.assertEqual((app.hidden, app.exited), (0, 1))
        app = self.App(True)
        app._quitting = True
        sf.App.on_close(app)
        self.assertEqual((app.hidden, app.exited), (0, 1))

    def test_minimized_launch_withdraws_only_with_a_tray(self):
        app = types.SimpleNamespace(_tray=object(), hidden=0, iconified=0)
        app.hide_to_tray = lambda: setattr(app, "hidden", app.hidden + 1)
        app.iconify = lambda: setattr(app, "iconified", app.iconified + 1)
        sf.App._start_minimized(app)
        self.assertEqual((app.hidden, app.iconified), (1, 0))
        app._tray = None
        sf.App._start_minimized(app)
        self.assertEqual((app.hidden, app.iconified), (1, 1))

    def test_hidden_window_keeps_firing_profiles(self):
        class HiddenApp(AutoFake):
            def __init__(self):
                super().__init__([profile(restore=False)])
                self._quitting = False
                self._closing = False
                self.hidden = self.exited = 0

            def tray_enabled(self):
                return True

            def start_tray(self):
                return True

            def hide_to_tray(self):
                self.hidden += 1

            def _exit_app(self):
                self.exited += 1

        app = HiddenApp()
        app.poll(set())
        sf.App.on_close(app)
        self.assertEqual((app.hidden, app.exited), (1, 0))
        self.assertFalse(app._closing)
        app.poll({"game.exe"})
        self.assertEqual(len(app.poll({"game.exe"})), 1,
                         "hiding the window must not stop the watcher")


class TrayMenuActionsTest(unittest.TestCase):
    def test_undo_last_boost_prefers_the_live_restore(self):
        calls = []
        app = types.SimpleNamespace(prev_plan="guid", _gm_saved=False, undo_entry=None,
                                    restore=lambda: calls.append("restore"),
                                    undo_last_session=lambda: calls.append("undo"),
                                    notify=lambda t: calls.append(t))
        with mock.patch.object(sf, "log_event", lambda *a: None):
            sf.App.tray_undo(app)
        self.assertEqual(calls, ["restore"])

    def test_undo_last_boost_falls_back_to_the_journal_then_reports(self):
        calls = []
        app = types.SimpleNamespace(prev_plan=None, _gm_saved=False, undo_entry={"id": 1},
                                    restore=lambda: calls.append("restore"),
                                    undo_last_session=lambda: calls.append("undo"),
                                    notify=lambda t: calls.append(t))
        with mock.patch.object(sf, "log_event", lambda *a: None):
            sf.App.tray_undo(app)
        self.assertEqual(calls, ["undo"])
        app.undo_entry = None
        with mock.patch.object(sf, "log_event", lambda *a: None):
            sf.App.tray_undo(app)
        self.assertEqual(calls, ["undo", "NOTHING TO UNDO"])


class StartToggleTest(unittest.TestCase):
    def make_app(self):
        toggles = [FakeToggle(), FakeToggle()]
        saved = []
        app = types.SimpleNamespace(
            _autostart_busy=False, _autostart_state=False, _start_toggles=toggles,
            background_scan=lambda kind, work, done: done(work()),
            save_display=lambda: saved.append(True))
        app._sync_start_toggles = types.MethodType(sf.App._sync_start_toggles, app)
        return app, toggles, saved

    def test_start_toggle_updates_all_pages_and_saves(self):
        app, toggles, saved = self.make_app()
        with mock.patch.object(sf, "write_autostart", lambda on: True):
            sf.App.set_autostart(app, True)
        self.assertTrue(app._autostart_state)
        self.assertTrue(all(t.get() for t in toggles))
        self.assertEqual(saved, [True])

    def test_failed_write_puts_both_toggles_back(self):
        app, toggles, saved = self.make_app()
        with mock.patch.object(sf, "write_autostart", lambda on: False), \
                mock.patch.object(sf.messagebox, "showerror", lambda *a, **k: None):
            sf.App.set_autostart(app, True)
        self.assertFalse(app._autostart_state)
        self.assertFalse(any(t.get() for t in toggles))
        self.assertEqual(saved, [])

    def test_registry_truth_refreshes_the_toggles(self):
        app, toggles, saved = self.make_app()
        sf.App._autostart_loaded(app, True)
        self.assertTrue(app._autostart_state and toggles[0].get() and toggles[1].get())
        sf.App._autostart_loaded(app, None)          # read failed: keep the known state
        self.assertTrue(app._autostart_state and toggles[0].get())

    def test_startup_read_and_write_share_one_scan_kind(self):
        calls = []
        app, toggles, saved = self.make_app()

        def scan(kind, work, done):
            calls.append(kind)
            done(work())

        app.background_scan = scan
        app._autostart_loaded = types.MethodType(sf.App._autostart_loaded, app)
        app._autostart_state = True
        with mock.patch.object(sf, "autostart_enabled", lambda: False), \
                mock.patch.object(sf, "write_autostart", lambda on: True):
            sf.App.refresh_autostart(app)
            sf.App.set_autostart(app, True)
        self.assertEqual(calls, ["autostart", "autostart"],
                         "a slow read must be dropped by the write's generation")
        self.assertTrue(app._autostart_state)


class RealTrayProcessTest(unittest.TestCase):
    def test_tray_messages_queue_and_drain_without_crashing_tk(self):
        if os.name != "nt":
            self.skipTest("Windows tray")
        child = r'''
import ctypes, time, tkinter as tk
from ctypes import wintypes
import spaceflex as sf

class TrackProxy:
    def __init__(self, real):
        self._real = real
        self.cmd = 2
    def __getattr__(self, name):
        return getattr(self._real, name)
    def TrackPopupMenu(self, *args):
        return self.cmd

root = tk.Tk()
root.withdraw()
calls = []
tray = None
queue_event = None
target = 0
try:
    tray = sf.TrayIcon("test", lambda: calls.append("open"),
                       lambda: calls.append("undo"), lambda: calls.append("quit"))
    tray._u = TrackProxy(tray._u)
    u = ctypes.windll.user32
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.PostMessageW.restype = wintypes.BOOL
    def send(event):
        if not u.PostMessageW(tray._hwnd, sf.TrayIcon.WM_TRAY, 1, event):
            raise RuntimeError("PostMessageW failed")
        deadline = time.time() + 5
        while time.time() < deadline and len(calls) < target:
            root.update()
            tray.drain_actions()
            time.sleep(0.01)
        if len(calls) < target:
            raise RuntimeError("tray action timed out: %r" % (calls,))
    target = 1
    send(sf.TrayIcon.WM_LBUTTONDBLCLK)
    target = 2
    send(sf.TrayIcon.WM_RBUTTONUP)
    tray._u.cmd = 3
    target = 3
    send(sf.TrayIcon.WM_RBUTTONUP)
    if calls != ["open", "undo", "quit"]:
        raise AssertionError(calls)
    print("OK")
finally:
    if tray is not None:
        tray.stop()
    root.destroy()
'''
        out = subprocess.run([sys.executable, "-c", child], capture_output=True,
                             text=True, cwd=os.path.dirname(os.path.abspath(sf.__file__)),
                             timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr or out.stdout)
        self.assertIn("OK", out.stdout)


class TrayModeTest(unittest.TestCase):
    class App:
        def __init__(self, access="licensed", starts=True):
            self.access, self.starts = access, starts
            self.settings = {}
            self._tray = None
            self.tray_toggle = FakeToggle()
            self.tray_note = FakeLabel()
            self.started = self.stopped = 0

        def start_tray(self):
            self.started += 1
            if self.starts:
                self._tray = object()
            return self.starts

        def stop_tray(self):
            self.stopped += 1
            self._tray = None

        _bg_cfg = sf.App._bg_cfg
        tray_enabled = sf.App.tray_enabled
        _sync_tray_toggle = sf.App._sync_tray_toggle
        _update_tray_note = sf.App._update_tray_note
        set_tray = sf.App.set_tray

    def test_tray_inherits_profiles_licence(self):
        app = self.App("expired")
        app.settings = {"background": {"tray": True}}
        self.assertFalse(sf.App.tray_enabled(app))
        app.access = "licensed"
        self.assertTrue(sf.App.tray_enabled(app))

    def test_enabling_and_disabling_tray_persists_and_starts_icon(self):
        app = self.App("licensed")
        saved = []
        with mock.patch.object(sf, "save_settings", lambda s: saved.append(dict(s))):
            sf.App.set_tray(app, True)
        self.assertTrue(app.settings["background"]["tray"])
        self.assertEqual((app.started, app.stopped), (1, 0))
        self.assertTrue(app.tray_toggle.get())
        with mock.patch.object(sf, "save_settings", lambda s: saved.append(dict(s))):
            sf.App.set_tray(app, False)
        self.assertFalse(app.settings["background"]["tray"])
        self.assertEqual((app.started, app.stopped), (1, 1))
        self.assertFalse(app.tray_toggle.get())
        self.assertEqual(len(saved), 2)

    def test_expired_licence_cannot_enable_tray(self):
        app = self.App("expired")
        app.tray_toggle.set_state(True)
        with mock.patch.object(sf, "save_settings", lambda s: self.fail("must not save")):
            sf.App.set_tray(app, True)
        self.assertEqual(app.started, 0)
        self.assertEqual(app.tray_toggle.state, "disabled")
        self.assertFalse(app.tray_toggle.get())
        self.assertIn("FULL LICENSE", app.tray_note.text)

    def test_failed_tray_start_is_not_saved_as_on(self):
        app = self.App("licensed", starts=False)
        with mock.patch.object(sf, "save_settings", lambda s: self.fail("must not save")):
            sf.App.set_tray(app, True)
        self.assertEqual(app._bg_cfg(), {})
        self.assertFalse(app.tray_toggle.get())
        self.assertIn("UNAVAILABLE", app.tray_note.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
