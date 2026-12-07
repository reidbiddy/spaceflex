"""Headless checks for settings.json: atomic writes, a .bak of the last good file, and an
unreadable file quarantined to .bad instead of being parsed (and failing) on every launch.
"""
import json
import os
import shutil
import tempfile
import unittest

import spaceflex as sf


class SettingsFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_settings_")
        self._dir, self._file = sf.CONFIG_DIR, sf.SETTINGS_FILE
        sf.CONFIG_DIR = self.dir
        sf.SETTINGS_FILE = os.path.join(self.dir, "settings.json")

    def tearDown(self):
        sf.CONFIG_DIR, sf.SETTINGS_FILE = self._dir, self._file
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_round_trip_leaves_no_temp_file(self):
        data = {"first_run": 1700000000, "boost": {"plan": True, "gamemode": False}}
        sf.save_settings(data)
        self.assertEqual(sf.load_settings(), data)
        self.assertEqual(sorted(os.listdir(self.dir)), ["settings.json"])

    def test_save_keeps_the_previous_file_as_bak(self):
        sf.save_settings({"page": "OVERVIEW"})
        sf.save_settings({"page": "CLEANER"})
        self.assertEqual(sf.load_settings(), {"page": "CLEANER"})
        with open(sf.SETTINGS_FILE + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"page": "OVERVIEW"})

    def test_crash_mid_write_keeps_the_previous_file(self):
        good = {"page": "KEEP ME"}
        sf.save_settings(good)
        real_dump = json.dump

        def die(obj, f, **kw):
            f.write('{"page": "half')            # a kill mid-write leaves a truncated file
            raise OSError("disk full")

        sf.json.dump = die
        try:
            with self.assertRaises(OSError):
                sf.save_settings({"page": "new"})
        finally:
            sf.json.dump = real_dump
        self.assertEqual(sf.load_settings(), good)
        self.assertEqual(sorted(os.listdir(self.dir)), ["settings.json"])

    def test_unparseable_file_is_quarantined_to_bad(self):
        raw = '{"first_run": 1700000000, "boost": {'
        self.write("settings.json", raw)
        self.assertEqual(sf.load_settings(), {})
        self.assertFalse(os.path.exists(sf.SETTINGS_FILE))
        with open(sf.SETTINGS_FILE + ".bad", encoding="utf-8") as f:
            self.assertEqual(f.read(), raw)

    def test_unparseable_file_recovers_the_bak(self):
        sf.save_settings({"page": "GOOD"})
        sf.save_settings({"page": "NEWER"})        # .bak now holds GOOD
        self.write("settings.json", "not json at all")
        self.assertEqual(sf.load_settings(), {"page": "GOOD"})
        with open(sf.SETTINGS_FILE + ".bad", encoding="utf-8") as f:
            self.assertEqual(f.read(), "not json at all")

    def test_wrong_shape_is_quarantined(self):
        self.write("settings.json", json.dumps(["not", "a", "dict"]))
        self.assertEqual(sf.load_settings(), {})
        self.assertTrue(os.path.exists(sf.SETTINGS_FILE + ".bad"))

    def test_missing_file_is_a_normal_first_run(self):
        self.assertEqual(sf.load_settings(), {})
        self.assertFalse(os.path.exists(sf.SETTINGS_FILE + ".bak"))
        self.assertFalse(os.path.exists(sf.SETTINGS_FILE + ".bad"))

    def test_bad_file_from_an_earlier_launch_does_not_block_saving(self):
        self.write("settings.json.bad", "{stale")
        sf.save_settings({"page": "OVERVIEW"})
        self.assertEqual(sf.load_settings(), {"page": "OVERVIEW"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
