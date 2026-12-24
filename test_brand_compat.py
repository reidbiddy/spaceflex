"""Pin the Fettle exe name and the legacy SpaceFlex identities a rename must not touch.

The product and its exe are Fettle, but the repo, spec, settings folder, registry keys,
mutex and power-plan marker keep the old names so existing installs keep updating and
retaining their licences, trial anchors and applied plans.
"""
import inspect
import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

import release
import spaceflex as sf

ROOT = os.path.dirname(os.path.abspath(__file__))


class BrandIdentityTest(unittest.TestCase):
    def test_product_and_legacy_name_are_both_explicit(self):
        self.assertEqual(sf.APP_NAME, "Fettle")
        self.assertEqual(sf.LEGACY_NAME, "SpaceFlex")

    def test_legacy_paths_stay_stable(self):
        self.assertTrue(sf.CONFIG_DIR.endswith("SpaceFlex"))
        self.assertEqual(sf.APP_KEY, r"Software\SpaceFlex")
        self.assertEqual(sf.PLAN_NAME, "SpaceFlex High Performance")
        self.assertEqual(os.path.basename(sf.LOG_FILE), "spaceflex.log")
        default = inspect.signature(sf.claim_single_instance).parameters["name"].default
        self.assertEqual(default, r"Local\SpaceFlex_instance")
        self.assertEqual(os.path.basename(release.SPEC), "SpaceFlex.spec")
        self.assertEqual(sf.UPDATE_CONFIG["github_repo"], "reidbiddy/spaceflex")

    def test_build_and_asset_use_the_fettle_exe_name(self):
        self.assertEqual(os.path.basename(release.EXE), "Fettle.exe")
        with open(os.path.join(ROOT, "SpaceFlex.spec"), encoding="utf-8") as f:
            self.assertIn("name='Fettle'", f.read())
        with open(os.path.join(ROOT, "build.bat"), encoding="utf-8") as f:
            self.assertIn(r"dist\Fettle.exe", f.read())
        with open(os.path.join(ROOT, "update.bat"), encoding="utf-8") as f:
            bat = f.read()
        self.assertIn("/releases/latest/download/Fettle.exe", bat)
        self.assertIn(r"%~dp0SpaceFlex.exe", bat,
                      "the manual updater must still find an older SpaceFlex.exe install")

    def test_startup_displays_the_new_name_for_our_legacy_run_value(self):
        self.assertEqual(sf.startup_display_name("SpaceFlex"), "Fettle")
        self.assertEqual(sf.startup_display_name("Steam"), "Steam")
        self.assertEqual(sf.startup_display_name("SpaceFlex Helper"), "SpaceFlex Helper")

    def test_autostart_keeps_the_legacy_registry_value(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        written = {}
        fake = SimpleNamespace(
            HKEY_CURRENT_USER=object(), KEY_SET_VALUE=1, REG_SZ=1,
            OpenKey=lambda *a, **k: Key(),
            SetValueEx=lambda k, name, res, typ, value: written.__setitem__("set", name),
            DeleteValue=lambda k, name: written.__setitem__("del", name),
        )
        with mock.patch.object(sf, "winreg", fake):
            self.assertTrue(sf.write_autostart(True))
            self.assertTrue(sf.write_autostart(False))
        self.assertEqual(written["set"], "SpaceFlex",
                         "a new Run value would duplicate the old startup entry")
        self.assertEqual(written["del"], "SpaceFlex",
                         "turning autostart off must remove the entry older builds wrote")


class ReleaseNameTest(unittest.TestCase):
    def test_release_title_follows_app_name(self):
        with open(os.path.join(ROOT, "spaceflex.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(release.get_name(src), sf.APP_NAME)

    def test_publish_titles_the_release_with_the_current_name(self):
        calls = []

        def fake_run(cmd, quiet=False):
            calls.append(list(cmd))
            # auth succeeds, the tag does not exist yet -> create a release
            rc = 1 if cmd[:3] == ["gh", "release", "view"] else 0
            return subprocess.CompletedProcess(cmd, rc, "", "")

        with mock.patch.object(release, "find_gh", return_value="gh"), \
                mock.patch.object(release, "run", fake_run), \
                mock.patch.object(release, "read_source",
                                  return_value='APP_NAME = "Fettle"\n'):
            self.assertIsNone(release.publish("someone/spaceflex", "3.0.0"))
        create = next(c for c in calls if c[:3] == ["gh", "release", "create"])
        self.assertEqual(create[create.index("--title") + 1], "Fettle 3.0.0")
        self.assertEqual(os.path.basename(create[4]), "Fettle.exe",
                         "the release asset carries the Fettle.exe name")


if __name__ == "__main__":
    unittest.main(verbosity=2)
