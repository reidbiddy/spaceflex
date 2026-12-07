"""Headless checks for profiles.json: atomic writes, a .bak of the last good file, and an
unreadable file quarantined to .bad so it cannot replace that backup.
"""
import json
import os
import shutil
import tempfile
import unittest

import spaceflex as sf


class ProfilesFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_profiles_")
        self._dir, self._file = sf.CONFIG_DIR, sf.PROFILE_FILE
        sf.CONFIG_DIR = self.dir
        sf.PROFILE_FILE = os.path.join(self.dir, "profiles.json")

    def tearDown(self):
        sf.CONFIG_DIR, sf.PROFILE_FILE = self._dir, self._file
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, text):
        with open(sf.PROFILE_FILE, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def test_round_trip_leaves_no_temp_file(self):
        profiles = [{"name": "Testing", "exe": r"C:\Games\a.exe", "gpu": True}]
        sf.save_profiles(profiles)
        self.assertEqual(sf.load_profiles(), profiles)
        self.assertEqual(os.listdir(self.dir), ["profiles.json"])

    def test_save_keeps_the_previous_file_as_bak(self):
        first = [{"name": "First"}]
        second = [{"name": "Second"}]
        sf.save_profiles(first)
        sf.save_profiles(second)
        self.assertEqual(sf.load_profiles(), second)
        with open(sf.PROFILE_FILE + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), first)

    def test_crash_mid_write_keeps_the_previous_file_and_no_temp(self):
        good = [{"name": "Keep me", "exe": r"C:\Games\b.exe"}]
        sf.save_profiles(good)
        real_dump = json.dump

        def die(obj, f, **kw):
            f.write('{"name": "half')           # a kill mid-write leaves a truncated file
            raise OSError("disk full")

        sf.json.dump = die
        try:
            with self.assertRaises(OSError):
                sf.save_profiles([{"name": "new"}])
        finally:
            sf.json.dump = real_dump
        self.assertEqual(sf.load_profiles(), good)
        self.assertEqual(os.listdir(self.dir), ["profiles.json"])

    def test_unparseable_file_is_quarantined_to_bad(self):
        raw = '{"name": "Testing", "exe": "C:\\\\Games\\\\a.exe"'      # truncated JSON
        self.write(raw)
        self.assertEqual(sf.load_profiles(), [])
        self.assertFalse(os.path.exists(sf.PROFILE_FILE))
        self.assertEqual(self.read("profiles.json.bad"), raw)
        self.assertFalse(os.path.exists(sf.PROFILE_FILE + ".bak"))

    def test_unparseable_file_recovers_the_bak(self):
        good = [{"name": "Good"}]
        sf.save_profiles(good)
        sf.save_profiles([{"name": "Newer"}])      # .bak now holds good
        self.write("not json at all")
        self.assertEqual(sf.load_profiles(), good)
        self.assertEqual(self.read("profiles.json.bad"), "not json at all")
        with open(sf.PROFILE_FILE + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), good)

    def test_wrong_shape_is_quarantined(self):
        self.write(json.dumps({"name": "not a list"}))
        self.assertEqual(sf.load_profiles(), [])
        self.assertTrue(os.path.exists(sf.PROFILE_FILE + ".bad"))

    def test_missing_file_creates_no_backup(self):
        self.assertEqual(sf.load_profiles(), [])
        self.assertEqual(os.listdir(self.dir), [])

    def test_save_does_not_back_up_an_unparseable_file_over_the_good_bak(self):
        good = [{"name": "Good"}]
        sf.save_profiles(good)
        sf.save_profiles([{"name": "Newer"}])      # .bak = good
        self.write("{ corrupt")                    # live file is bad before any load
        sf.save_profiles([{"name": "Fresh"}])
        with open(sf.PROFILE_FILE + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), good)


if __name__ == "__main__":
    unittest.main(verbosity=2)
