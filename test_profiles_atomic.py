"""Headless checks for profiles.json: atomic writes and an unreadable file kept as .bak."""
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

    def test_round_trip_leaves_no_temp_file(self):
        profiles = [{"name": "Testing", "exe": r"C:\Games\a.exe", "gpu": True}]
        sf.save_profiles(profiles)
        self.assertEqual(sf.load_profiles(), profiles)
        self.assertEqual(os.listdir(self.dir), ["profiles.json"])

    def test_crash_mid_write_keeps_the_previous_file(self):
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
        # the real file is untouched; a leftover .tmp from the dead write is harmless,
        # because the next save truncates it before writing
        self.assertEqual(sf.load_profiles(), good)
        self.assertFalse(os.path.exists(sf.PROFILE_FILE + ".bak"))

    def test_unparseable_file_is_kept_as_bak(self):
        raw = '{"name": "Testing", "exe": "C:\\\\Games\\\\a.exe"'      # truncated JSON
        with open(sf.PROFILE_FILE, "w", encoding="utf-8") as f:
            f.write(raw)
        self.assertEqual(sf.load_profiles(), [])
        self.assertFalse(os.path.exists(sf.PROFILE_FILE))
        with open(sf.PROFILE_FILE + ".bak", encoding="utf-8") as f:
            self.assertEqual(f.read(), raw)

    def test_wrong_shape_is_kept_as_bak(self):
        with open(sf.PROFILE_FILE, "w", encoding="utf-8") as f:
            json.dump({"name": "not a list"}, f)
        self.assertEqual(sf.load_profiles(), [])
        self.assertTrue(os.path.exists(sf.PROFILE_FILE + ".bak"))

    def test_missing_file_creates_no_backup(self):
        self.assertEqual(sf.load_profiles(), [])
        self.assertFalse(os.path.exists(sf.PROFILE_FILE + ".bak"))


if __name__ == "__main__":
    unittest.main()
