"""gpu_pref_target must refuse a launcher without taking the OFF switch with it.

Windows keys UserGpuPreferences by executable path. A launcher's .exe is a real, existing
.exe, so the old check accepted steam.exe, wrote a value, and reported GPU HIGH for a
setting that changes nothing when the game starts. The write side now refuses a launcher;
the read and delete sides must still resolve one, or a value written before the guard
existed could never be cleared from the app. Temp files and a fake registry only.
"""
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import spaceflex as sf


class FakeWinreg:
    """The HKCU UserGpuPreferences key, in memory."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self, values=None, ignore_delete=False):
        self.values = dict(values or {})
        self.ignore_delete = ignore_delete
        self.set_calls, self.deletes, self.created = [], [], []

    def OpenKey(self, _root, _sub):
        return self

    def CreateKeyEx(self, root, sub, _reserved, access):
        self.created.append((root, sub, access))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def EnumValue(self, _key, index):
        items = list(self.values.items())
        if index >= len(items):
            raise FileNotFoundError(22, "no more data")
        return items[index][0], items[index][1], self.REG_SZ

    def SetValueEx(self, _key, name, _reserved, _kind, data):
        self.set_calls.append((name, data))
        self.values[name] = data

    def DeleteValue(self, _key, name):
        self.deletes.append(name)
        if not self.ignore_delete:
            self.values.pop(name, None)


class FakeToggle:
    """The one method set_profile_gpu uses to put the switch back."""

    def __init__(self):
        self.state = True

    def set_state(self, state):
        self.state = state


class FakeField:
    def __init__(self, text):
        self.text = text

    def get(self):
        return self.text


class FakeStatus:
    """The status line set_profile_gpu writes before it starts the worker."""

    def __init__(self):
        self.text = None

    def configure(self, text=None, text_color=None):
        self.text = text


class Recorder:
    """Stands in for threading.Thread: records the worker instead of running it."""

    started = []

    def __init__(self, target=None, args=(), daemon=False):
        self.target, self.args, self.daemon = target, args, daemon

    def start(self):
        Recorder.started.append(self)


class GpuPrefTargetTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gput_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make(self, name, body=b"MZ"):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(body)
        return path

    def fake_registry(self, values=None, ignore_delete=False):
        """Patch winreg and normcase the way test_gpu_pref_set does, for the same reason."""
        fake = FakeWinreg(values, ignore_delete)
        for patcher in (mock.patch.object(sf, "winreg", fake),
                        mock.patch.object(sf.os.path, "normcase", lambda p: str(p).lower())):
            patcher.start()
            self.addCleanup(patcher.stop)
        return fake

    def test_a_games_own_exe_is_accepted_absolute(self):
        exe = self.make("Game.exe")
        self.assertEqual(sf.gpu_pref_target(exe), os.path.abspath(exe))

    def test_every_launcher_the_app_knows_is_refused(self):
        self.assertTrue(sf.LAUNCHER_EXES, "the LAUNCHER group of STOPPABLE must not be empty")
        for name in sorted(sf.LAUNCHER_EXES):
            with self.subTest(name=name):
                self.assertEqual(
                    sf.gpu_pref_target(self.make(name)), "",
                    f"{name} is a launcher: the setting would never reach the game")

    def test_the_launcher_set_covers_the_stores_a_user_would_browse_to(self):
        for name in ("steam.exe", "epicgameslauncher.exe", "battle.net.exe", "origin.exe",
                     "eadesktop.exe", "ubisoftconnect.exe", "galaxyclient.exe",
                     "riotclientux.exe", "overwolf.exe", "rockstargameslauncher.exe",
                     "playnite.desktopapp.exe", "itch.exe", "heroic.exe", "amazongames.exe",
                     "xboxpcapp.exe"):
            with self.subTest(name=name):
                self.assertIn(name, sf.LAUNCHER_EXES)

    def test_the_refusal_ignores_case_and_wrapping_quotes(self):
        exe = self.make("Steam.EXE")
        self.assertEqual(sf.gpu_pref_target(f'"{exe}"'), "",
                         "explorer's quoted copy-as-path must not slip past the guard")
        self.assertTrue(sf.is_launcher_exe(f'  "{exe}"  '))

    def test_a_game_whose_name_contains_a_launcher_is_accepted(self):
        self.assertTrue(sf.gpu_pref_target(self.make("SteamWorldDig.exe")))

    def test_a_game_inside_a_steam_library_is_accepted(self):
        lib = os.path.join(self.dir, "Steam", "steamapps", "common", "Game")
        os.makedirs(lib)
        exe = os.path.join(lib, "game.exe")
        with open(exe, "wb") as f:
            f.write(b"MZ")
        self.assertEqual(sf.gpu_pref_target(exe), os.path.abspath(exe),
                         "only the image name is judged, not the folder it lives in")

    def test_a_folder_named_like_an_exe_is_still_refused(self):
        folder = os.path.join(self.dir, "Folder.exe")      # .exe name, but a directory
        os.mkdir(folder)
        self.assertEqual(sf.gpu_pref_target(folder), "")

    def test_a_shortcut_is_still_refused(self):
        self.assertEqual(sf.gpu_pref_target(self.make("Game.lnk")), "")

    def test_read_and_delete_still_resolve_a_launcher(self):
        exe = self.make("steam.exe")
        self.assertEqual(sf.gpu_pref_target(exe), "", "the write side refuses it")
        self.assertEqual(sf.gpu_pref_exe(exe), os.path.abspath(exe),
                         "the read/delete side must still find it")

    def test_a_stored_launcher_entry_is_reported_and_off_clears_it(self):
        exe = self.make("steam.exe")
        target = os.path.abspath(exe)
        fake = self.fake_registry({target.upper(): "GpuPreference=2;"})
        self.assertTrue(sf.gpu_pref_is_high(exe), "the badge reports what Windows holds")
        self.assertTrue(sf.gpu_pref_set(exe, False), "OFF has to be able to clear it")
        self.assertEqual(fake.deletes, [target.upper()], "Windows' own spelling is removed")
        self.assertEqual(fake.values, {})

    def test_off_reports_a_delete_windows_did_not_apply(self):
        exe = self.make("steam.exe")
        target = os.path.abspath(exe)
        self.fake_registry({target.upper(): "GpuPreference=2;"}, ignore_delete=True)
        self.assertFalse(sf.gpu_pref_set(exe, False),
                         "a delete Windows accepted but did not apply is a failure")

    def test_on_is_still_refused_without_touching_the_registry(self):
        fake = self.fake_registry()
        self.assertFalse(sf.gpu_pref_set(self.make("EpicGamesLauncher.exe"), True))
        self.assertEqual(fake.created, [])
        self.assertEqual(fake.set_calls, [])


class GpuPrefRefusalTest(unittest.TestCase):
    """One explanation for the same mistake, whichever place asks."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gput_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make(self, name):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(b"MZ")
        return path

    def test_a_game_exe_needs_no_explanation(self):
        self.assertEqual(sf.gpu_pref_refusal(self.make("Game.exe")), "")

    def test_a_launcher_is_named_and_the_folder_is_given(self):
        note = sf.gpu_pref_refusal(self.make("steam.exe"))
        self.assertIn("launcher, not the game", note)
        self.assertIn("steamapps", note)

    def test_an_empty_box_or_a_shortcut_points_at_the_game_exe(self):
        for value in ("", self.make("Game.lnk")):
            with self.subTest(value=value):
                self.assertIn("Put the game's .exe in LAUNCH first",
                              sf.gpu_pref_refusal(value))


class GpuToggleTest(unittest.TestCase):
    """The toggle itself: what it refuses, and what it still lets through."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gput_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make(self, name):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(b"MZ")
        return path

    def press(self, path, state, ask=True):
        Recorder.started = []
        app = types.SimpleNamespace(pf_path=FakeField(path), pf_gpu=FakeToggle(),
                                    pf_status=FakeStatus(),
                                    _gpu_pref_worker=sf.App._gpu_pref_worker)
        shown, asked = [], []
        with mock.patch.object(sf.messagebox, "showinfo", lambda *a: shown.append(a)), \
                mock.patch.object(sf.messagebox, "askyesno",
                                  lambda *a: asked.append(a) or ask), \
                mock.patch.object(sf.threading, "Thread", Recorder):
            sf.App.set_profile_gpu(app, state)
        return app, shown, Recorder.started, asked

    def test_a_launcher_is_refused_named_and_never_written(self):
        app, shown, threads, asked = self.press(self.make("Steam.exe"), True)
        self.assertEqual(threads, [], "a launcher must never reach the registry")
        self.assertEqual(asked, [], "nothing is confirmed for a path that was refused")
        self.assertEqual(len(shown), 1, "the refusal has to be explained")
        self.assertIn("launcher, not the game", shown[0][1])
        self.assertIn("steamapps", shown[0][1], "say where the game's own .exe usually is")
        self.assertFalse(app.pf_gpu.state, "the switch goes back where it was")

    def test_off_still_sends_a_launcher_to_the_worker(self):
        _app, shown, threads, asked = self.press(self.make("Steam.exe"), False)
        self.assertEqual(shown, [], "clearing needs no explanation")
        self.assertEqual(asked, [], "clearing needs no confirmation either")
        self.assertEqual(len(threads), 1, "OFF must still reach the delete worker")
        self.assertIs(threads[0].target, sf.App._gpu_pref_worker)
        self.assertEqual(threads[0].args,
                         (os.path.abspath(os.path.join(self.dir, "Steam.exe")), False))

    def test_a_real_game_exe_asks_once_then_starts_the_worker(self):
        game = self.make("Game.exe")
        app, shown, threads, asked = self.press(game, True, ask=True)
        self.assertEqual(shown, [])
        self.assertEqual(len(asked), 1, "the confirmation is part of the flow")
        self.assertIn(os.path.abspath(game), asked[0][1], "the dialog names the exe it will set")
        self.assertEqual(len(threads), 1, "a game's own .exe must reach the write worker")
        self.assertIs(threads[0].target, sf.App._gpu_pref_worker)
        self.assertEqual(threads[0].args, (os.path.abspath(game), True))
        self.assertTrue(app.pf_gpu.state, "a confirmed write leaves the switch on")

    def test_declining_the_question_starts_nothing(self):
        app, shown, threads, asked = self.press(self.make("Game.exe"), True, ask=False)
        self.assertEqual(shown, [])
        self.assertEqual(len(asked), 1)
        self.assertEqual(threads, [], "no means no registry write")
        self.assertFalse(app.pf_gpu.state)

    def test_a_path_that_is_not_an_exe_keeps_the_old_message(self):
        _app, shown, threads, asked = self.press(os.path.join(self.dir, "Gone.exe"), True)
        self.assertEqual(threads, [])
        self.assertEqual(asked, [])
        self.assertEqual(len(shown), 1)
        self.assertIn("Put the game's .exe in LAUNCH first", shown[0][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
