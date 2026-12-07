"""game_path(): the one owner of the text a LAUNCH box holds.

Explorer's Copy as path wraps the path in quotes. That string used to be stored verbatim, so
the GPU preference and AUTO accepted the game while LAUNCH passed the quotes to
os.startfile() and failed. These tests pin the normaliser and that a profile holding such a
path (saved before the normaliser existed) still launches without them.
"""
import os
import tempfile
import unittest

import spaceflex as sf


class GamePathTest(unittest.TestCase):
    def test_quotes_and_whitespace_are_removed(self):
        self.assertEqual(sf.game_path('  "C:\\Games\\game.exe"  '), r"C:\Games\game.exe")

    def test_a_clean_path_is_unchanged(self):
        self.assertEqual(sf.game_path(r"C:\Games\game.exe"), r"C:\Games\game.exe")

    def test_a_shortcut_or_launcher_link_is_left_alone(self):
        self.assertEqual(sf.game_path('"C:\\Games\\My Game.lnk"'), r"C:\Games\My Game.lnk")
        self.assertEqual(sf.game_path("steam://rungameid/1"), "steam://rungameid/1")

    def test_empty_and_none_are_empty(self):
        self.assertEqual(sf.game_path(None), "")
        self.assertEqual(sf.game_path("   "), "")

    def test_gpu_pref_target_accepts_a_quoted_existing_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "game.exe")
            with open(exe, "wb") as f:
                f.write(b"MZ")
            self.assertEqual(sf.gpu_pref_target(f'"{exe}"'), exe)
            self.assertEqual(sf.gpu_pref_target(f'  "{exe}" '), exe)


class QuotedLaunchTest(unittest.TestCase):
    """A profile saved with a quoted path must still launch the program."""

    def test_launch_profile_strips_quotes_before_start_boost(self):
        app = type("FakeApp", (), {})()
        app.notify = lambda _text: None
        app.boosts = []
        app.start_boost = lambda *a, **kw: app.boosts.append((a, kw))
        pf = {"name": "Game", "process": "game.exe", "path": '"C:\\Games\\game.exe"',
              "plan": False, "gamemode": False, "boost": False, "gpu": True, "auto": False,
              "close": []}
        sf.App.launch_profile(app, pf)
        self.assertEqual(len(app.boosts), 1)
        args = app.boosts[0][0]
        self.assertEqual(args[3], r"C:\Games\game.exe",
                         "LAUNCH must not hand os.startfile a quoted path")
        self.assertEqual(args[5], r"C:\Games\game.exe",
                         "the GPU preference and LAUNCH must point at the same path")


if __name__ == "__main__":
    unittest.main(verbosity=2)
