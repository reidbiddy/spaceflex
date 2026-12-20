"""Headless tests for local game library detection (Steam, Epic, GOG).

All fixtures live in a temp directory; no real library, registry, or filesystem outside
the temp folder is read. The UI test only fills fields on a stand-in, never saves.
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import spaceflex as sf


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


class FakeButton:
    def __init__(self):
        self.state = "normal"

    def configure(self, **kw):
        if "state" in kw:
            self.state = kw["state"]


class GameLibraryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_games_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make_file(self, *parts, content=b"MZ"):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    @staticmethod
    def vdf_path(path):
        return path.replace("\\", "\\\\")

    def make_steam(self):
        root = os.path.join(self.dir, "Steam")
        second = os.path.join(self.dir, "SteamLibrary")
        os.makedirs(os.path.join(root, "steamapps"), exist_ok=True)
        os.makedirs(os.path.join(second, "steamapps"), exist_ok=True)
        vdf = ('"libraryfolders"\n{\n'
               f'    "0"\n    {{\n        "path"      "{self.vdf_path(root)}"\n    }}\n'
               f'    "1"\n    {{\n        "path"      "{self.vdf_path(second)}"\n    }}\n'
               '}\n')
        self.make_file("Steam", "steamapps", "libraryfolders.vdf", content=vdf)
        self.make_file("Steam", "steamapps", "appmanifest_100.acf", content=(
            '"AppState"\n{\n    "appid" "100"\n    "name" "Portal Test"\n'
            '    "installdir" "Portal Test"\n}\n'))
        game_exe = self.make_file("Steam", "steamapps", "common", "Portal Test",
                                  "PortalTest.exe")
        self.make_file("Steam", "steamapps", "common", "Portal Test",
                       "UnityCrashHandler64.exe")
        self.make_file("Steam", "steamapps", "common", "Portal Test", "unins000.exe")
        self.make_file("Steam", "steamapps", "common", "Portal Test", "_CommonRedist",
                       "DirectX", "dxsetup.exe")
        self.make_file("SteamLibrary", "steamapps", "appmanifest_200.acf", content=(
            '"AppState"\n{\n    "appid" "200"\n    "name" "Second Game"\n'
            '    "installdir" "SecondGame"\n}\n'))
        second_exe = self.make_file("SteamLibrary", "steamapps", "common", "SecondGame",
                                    "Binaries", "Win64", "SecondGame-Win64-Shipping.exe")
        self.make_file("SteamLibrary", "steamapps", "common", "SecondGame",
                       "Binaries", "Win64", "CrashReportClient.exe")
        return root, second, game_exe, second_exe

    def test_steam_reads_library_folders_and_app_manifests(self):
        root, _second, exe1, exe2 = self.make_steam()
        games = sf.scan_steam_games(root)
        by_name = {g["name"]: g for g in games}
        self.assertEqual(set(by_name), {"Portal Test", "Second Game"})
        self.assertEqual(os.path.normcase(by_name["Portal Test"]["exe"]), os.path.normcase(exe1))
        self.assertEqual(os.path.normcase(by_name["Second Game"]["exe"]), os.path.normcase(exe2))
        self.assertTrue(all(g["source"] == "STEAM" for g in games))

    @unittest.skipUnless(os.name == "nt", "legacy VDF paths are drive-letter paths")
    def test_legacy_numbered_library_folders_are_read(self):
        second = os.path.join(self.dir, "LegacyLibrary")
        os.makedirs(os.path.join(second, "steamapps"), exist_ok=True)
        root = os.path.join(self.dir, "SteamLegacy")
        os.makedirs(os.path.join(root, "steamapps"), exist_ok=True)
        vdf = ('"libraryfolders"\n{\n'
               f'    "1"      "{self.vdf_path(second)}"\n'
               '}\n')
        self.make_file("SteamLegacy", "steamapps", "libraryfolders.vdf", content=vdf)
        dirs = sf._steam_library_dirs(root)
        self.assertIn(os.path.normcase(second), {os.path.normcase(d) for d in dirs})
        self.assertIn(os.path.normcase(root), {os.path.normcase(d) for d in dirs})

    def test_best_game_exe_prefers_the_named_exe_and_skips_helpers(self):
        folder = os.path.join(self.dir, "SomeGame")
        crash = self.make_file("SomeGame", "UnityCrashHandler64.exe")
        helper = self.make_file("SomeGame", "CrashReportClient.exe")
        game = self.make_file("SomeGame", "SomeGame.exe")
        picked = sf.best_game_exe(folder, "Some Game")
        self.assertEqual(os.path.normcase(picked), os.path.normcase(game))
        self.assertNotIn(os.path.normcase(picked), {os.path.normcase(crash),
                                                    os.path.normcase(helper)})
        self.make_file("LauncherOnly", "steam.exe")
        self.assertEqual(sf.best_game_exe(os.path.join(self.dir, "LauncherOnly"), "Steam"),
                         "", "launchers are never offered as the game .exe")

    def make_epic(self):
        manifests = os.path.join(self.dir, "EpicManifests")
        install = os.path.join(self.dir, "EpicGames", "Epic Game")
        exe = self.make_file("EpicGames", "Epic Game", "Binaries", "Win64", "EpicGame.exe")
        manifest = {"DisplayName": "Epic Game", "InstallLocation": install,
                    "LaunchExecutable": r"Binaries\Win64\EpicGame.exe"}
        self.make_file("EpicManifests", "epic.item", content=json.dumps(manifest))
        self.make_file("EpicManifests", "broken.item", content="{not json")
        fallback_dir = os.path.join(self.dir, "EpicGames", "Fallback Game")
        fallback_exe = self.make_file("EpicGames", "Fallback Game", "FallbackGame.exe")
        self.make_file("EpicManifests", "fallback.item", content=json.dumps(
            {"DisplayName": "Fallback Game", "InstallLocation": fallback_dir,
             "LaunchExecutable": ""}))
        return manifests, exe, fallback_exe

    def test_epic_reads_item_manifests_and_falls_back_to_scanning(self):
        manifests, exe, fallback_exe = self.make_epic()
        games = sf.scan_epic_games(manifests)
        by_name = {g["name"]: g for g in games}
        self.assertEqual(set(by_name), {"Epic Game", "Fallback Game"})
        self.assertEqual(os.path.normcase(by_name["Epic Game"]["exe"]), os.path.normcase(exe))
        self.assertEqual(os.path.normcase(by_name["Fallback Game"]["exe"]),
                         os.path.normcase(fallback_exe))
        self.assertTrue(all(g["source"] == "EPIC" for g in games))

    def make_gog(self):
        exe1 = self.make_file("GOG", "Adventure", "Adventure.exe")
        exe2 = self.make_file("GOG", "Launched", "Launched.exe")
        entries = [
            {"name": "GOG Adventure", "path": os.path.join(self.dir, "GOG", "Adventure"),
             "exe": "Adventure.exe"},
            {"name": "GOG Launched", "path": os.path.join(self.dir, "GOG", "Launched"),
             "launch": f'"{exe2}" --windowed'},
            {"name": "Missing", "path": os.path.join(self.dir, "GOG", "Nope"), "exe": ""},
        ]
        return entries, exe1, exe2

    def test_gog_reads_entry_paths_and_launch_command(self):
        entries, exe1, exe2 = self.make_gog()
        games = sf.scan_gog_games(entries)
        by_name = {g["name"]: g for g in games}
        self.assertEqual(set(by_name), {"GOG Adventure", "GOG Launched"})
        self.assertEqual(os.path.normcase(by_name["GOG Adventure"]["exe"]),
                         os.path.normcase(exe1))
        self.assertEqual(os.path.normcase(by_name["GOG Launched"]["exe"]),
                         os.path.normcase(exe2))
        self.assertTrue(all(g["source"] == "GOG" for g in games))

    def test_scan_combines_sources_sorts_and_deduplicates(self):
        root, _second, exe1, _exe2 = self.make_steam()
        manifests, epic_exe, _fallback = self.make_epic()
        gog_entries, _gog1, _gog2 = self.make_gog()
        gog_entries.append({"name": "Duplicate Of Epic", "path": os.path.dirname(epic_exe),
                            "exe": os.path.basename(epic_exe)})
        games = sf.scan_game_libraries(steam_roots=[root], epic_manifests=manifests,
                                       gog_entries=gog_entries)
        names = [g["name"] for g in games]
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertIn("Portal Test", names)
        self.assertIn("Second Game", names)
        self.assertIn("Epic Game", names)
        self.assertIn("GOG Adventure", names)
        self.assertNotIn("Duplicate Of Epic", names, "same .exe must appear once")
        self.assertTrue(all(g["process"] == os.path.basename(g["exe"]) for g in games))
        self.assertEqual(sum(1 for g in games if os.path.normcase(g["exe"]) ==
                             os.path.normcase(exe1)), 1)
        self.assertEqual({g["source"] for g in games}, {"STEAM", "EPIC", "GOG"})

    def test_no_installed_games_returns_an_empty_list(self):
        games = sf.scan_game_libraries(steam_roots=[], epic_manifests=self.dir,
                                       gog_entries=[])
        self.assertEqual(games, [])


class ProfilesGameUiTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sf, "log_event", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def test_use_detected_game_fills_name_process_and_path(self):
        app = type("App", (), {})()
        app.pf_name, app.pf_proc, app.pf_path = FakeEntry(), FakeEntry(), FakeEntry()
        app.pf_status = FakeLabel()
        game = {"name": "Portal Test", "exe": r"C:\Games\Portal Test\PortalTest.exe",
                "source": "STEAM", "process": "PortalTest.exe"}
        sf.App.use_detected_game(app, game)
        self.assertEqual(app.pf_name.get(), "Portal Test")
        self.assertEqual(app.pf_proc.get(), "PortalTest.exe")
        self.assertEqual(app.pf_path.get(), game["exe"])
        self.assertIn("LOADED PORTAL TEST", app.pf_status.text)

    def test_empty_scan_says_no_games_found_plainly(self):
        created = []

        class Label:
            def __init__(self, parent, text="", **_kw):
                self.text = text
                created.append(self)

            def pack(self, **_kw):
                pass

        class ListFrame:
            def winfo_children(self):
                return []

        app = type("App", (), {})()
        app.games_btn = FakeButton()
        app.games_status = FakeLabel()
        app.games_list = ListFrame()
        with mock.patch.object(sf.ctk, "CTkLabel", Label):
            sf.App._games_done(app, [])
        self.assertEqual(app.games_btn.state, "normal")
        self.assertEqual(app.games_status.text, "")
        self.assertEqual([w.text for w in created], ["NO GAMES FOUND"])

    def test_detect_games_runs_the_scan_through_background_scan(self):
        calls = []
        app = type("App", (), {})()
        app.games_btn = FakeButton()
        app.games_status = FakeLabel()
        app._games_done = lambda result: None
        app.background_scan = lambda kind, work, done: calls.append((kind, work))
        sf.App.detect_games(app)
        self.assertEqual(calls, [("games", sf.scan_game_libraries)])
        self.assertEqual(app.games_btn.state, "disabled")
        self.assertIn("SCANNING", app.games_status.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
