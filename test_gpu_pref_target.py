"""gpu_pref_target must refuse a launcher, not just anything that is not an .exe.

Windows keys UserGpuPreferences by executable path. A launcher's .exe is a real, existing
.exe, so the old check accepted steam.exe, wrote a value, and reported GPU HIGH for a
setting that changes nothing when the game starts. These tests use temp files and a fake
registry only; no real registry value is read or written.
"""
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import spaceflex as sf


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


class GpuPrefTargetTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gput_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make(self, name, body=b"MZ"):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(body)
        return path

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

    def test_the_launcher_set_comes_from_the_stoppable_table(self):
        expected = {key if key.endswith(".exe") else key + ".exe"
                    for key, (_label, group, _default) in sf.STOPPABLE.items()
                    if group == "LAUNCHER"}
        self.assertEqual(set(sf.LAUNCHER_EXES), expected,
                         "one list of launchers, so BACKGROUND and the GPU guard cannot drift")

    def test_the_refusal_ignores_case_and_wrapping_quotes(self):
        exe = self.make("Steam.EXE")
        self.assertEqual(sf.gpu_pref_target(f'"{exe}"'), "",
                         "explorer's quoted copy-as-path must not slip past the guard")
        self.assertTrue(sf.is_launcher_exe(f'  "{exe}"  '))

    def test_a_game_whose_name_contains_a_launcher_is_accepted(self):
        self.assertTrue(sf.gpu_pref_target(self.make("SteamWorldDig.exe")))

    def test_a_folder_named_like_an_exe_is_still_refused(self):
        folder = os.path.join(self.dir, "Folder.exe")      # .exe name, but a directory
        os.mkdir(folder)
        self.assertEqual(sf.gpu_pref_target(folder), "")

    def test_a_shortcut_is_still_refused(self):
        self.assertEqual(sf.gpu_pref_target(self.make("Game.lnk")), "")

    def test_a_stored_launcher_entry_is_not_reported_as_high(self):
        exe = self.make("steam.exe")

        def no_read():
            raise AssertionError("a launcher cannot be high, so nothing should be read")

        with mock.patch.object(sf, "_gpu_prefs", no_read):
            self.assertFalse(sf.gpu_pref_is_high(exe))

    def test_setting_a_launcher_never_opens_the_registry(self):
        fake = mock.Mock()
        with mock.patch.object(sf, "winreg", fake):
            self.assertFalse(sf.gpu_pref_set(self.make("EpicGamesLauncher.exe"), True))
        fake.CreateKeyEx.assert_not_called()
        fake.SetValueEx.assert_not_called()


class GpuToggleRefusalTest(unittest.TestCase):
    """The toggle itself: a launcher is refused with a message that says what to do."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gput_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.exe = os.path.join(self.dir, "Steam.exe")
        with open(self.exe, "wb") as f:
            f.write(b"MZ")

    def press(self, path, state=True):
        app = types.SimpleNamespace(pf_path=FakeField(path), pf_gpu=FakeToggle())
        shown, writes = [], []
        with mock.patch.object(sf.messagebox, "showinfo", lambda *a: shown.append(a)), \
                mock.patch.object(sf.messagebox, "askyesno", lambda *a: False), \
                mock.patch.object(sf, "gpu_pref_set", lambda *a: writes.append(a)), \
                mock.patch.object(sf.threading, "Thread",
                                  side_effect=AssertionError("no worker for a refusal")):
            sf.App.set_profile_gpu(app, state)
        return app, shown, writes

    def test_a_launcher_is_refused_named_and_never_written(self):
        app, shown, writes = self.press(self.exe)
        self.assertEqual(writes, [], "a launcher must never reach the registry")
        self.assertEqual(len(shown), 1, "the refusal has to be explained")
        self.assertIn("launcher, not the game", shown[0][1])
        self.assertIn("steamapps", shown[0][1], "say where the game's own .exe usually is")
        self.assertFalse(app.pf_gpu.state, "the switch goes back where it was")

    def test_a_path_that_is_not_an_exe_keeps_the_old_message(self):
        _app, shown, writes = self.press(os.path.join(self.dir, "Gone.exe"))
        self.assertEqual(writes, [])
        self.assertEqual(len(shown), 1)
        self.assertIn("Put the game's .exe in LAUNCH first", shown[0][1])

    def test_a_real_game_exe_still_reaches_the_ask_then_the_worker(self):
        game = os.path.join(self.dir, "Game.exe")
        with open(game, "wb") as f:
            f.write(b"MZ")
        _app, shown, writes = self.press(game)
        # askyesno is faked to False, so the toggle goes back and nothing is written; the
        # point is only that a game's own .exe is not refused by the launcher guard
        self.assertEqual(shown, [])
        self.assertEqual(writes, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
