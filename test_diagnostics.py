"""Headless checks for the local crash log and the COPY DIAGNOSTICS report.

No window is created and nothing leaves the machine: the log goes to a temp folder and the
clipboard path is not exercised here (that needs a real Tk root).
"""
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

import spaceflex as sf

USER = "Alice_Builds"
HOME = r"C:\Users\Alice_Builds"
APPDATA = HOME + r"\AppData\Roaming"
TEMP = HOME + r"\AppData\Local\Temp"


class RedactTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {
            "USERPROFILE": HOME, "APPDATA": APPDATA,
            "LOCALAPPDATA": HOME + r"\AppData\Local", "TEMP": TEMP, "USERNAME": USER})
        self.env.start()
        self._secrets = set(sf._log_secrets)
        sf._log_secrets.clear()

    def tearDown(self):
        sf._log_secrets.clear()
        sf._log_secrets.update(self._secrets)
        self.env.stop()

    def test_email_is_redacted(self):
        self.assertEqual(sf.redact("mail alice@example.com for help"),
                         "mail <email> for help")

    def test_registered_secret_is_redacted(self):
        sf.remember_secret("KEY-1234-5678")
        out = sf.redact("activating KEY-1234-5678 now")
        self.assertNotIn("KEY-1234", out)
        self.assertIn("[redacted]", out)

    def test_userprofile_path_is_redacted(self):
        out = sf.redact(r"saved to C:\Users\Alice_Builds\Desktop\a.txt")
        self.assertEqual(out, r"saved to <userprofile>\Desktop\a.txt")

    def test_appdata_and_temp_paths_are_redacted(self):
        out = sf.redact(f"cfg {APPDATA}\\SpaceFlex and tmp {TEMP}\\x.log")
        self.assertNotIn(USER, out)
        self.assertIn("<appdata>", out)
        self.assertIn("<temp>", out)

    def test_forward_slash_home_is_redacted(self):
        out = sf.redact(HOME.replace("\\", "/") + "/notes.txt")
        self.assertEqual(out, "<userprofile>/notes.txt")

    def test_repr_escaped_path_is_redacted(self):
        out = sf.redact(HOME.replace("\\", "\\\\") + "\\\\notes.txt")
        self.assertNotIn(USER, out)
        self.assertIn("<userprofile>", out)

    def test_profile_path_is_redacted_without_the_environment(self):
        blank = {"USERPROFILE": "", "APPDATA": "", "LOCALAPPDATA": "", "TEMP": "",
                 "TMP": "", "USERNAME": "", "USER": ""}
        with mock.patch.dict(os.environ, blank):
            out = sf.redact(r"opened C:\Users\Bob\file.txt")
        self.assertEqual(out, r"opened C:\Users\<user>\file.txt")

    def test_bare_username_is_redacted(self):
        out = sf.redact(f"owner {USER} ran it")
        self.assertNotIn(USER, out)
        self.assertIn("<user>", out)

    def test_unrelated_text_is_untouched(self):
        text = "POWER PLAN OK  GAME MODE ON  2 PROCESSES CLOSED"
        self.assertEqual(sf.redact(text), text)


class LogFixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_diag_")
        self.saved = (sf.CONFIG_DIR, sf.LOG_FILE, sf.LOG_MAX_BYTES)
        sf.CONFIG_DIR = self.dir
        sf.LOG_FILE = os.path.join(self.dir, "spaceflex.log")
        sf.LOG_MAX_BYTES = 10 ** 6
        self._secrets = set(sf._log_secrets)
        sf._log_secrets.clear()

    def tearDown(self):
        sf.CONFIG_DIR, sf.LOG_FILE, sf.LOG_MAX_BYTES = self.saved
        sf._log_secrets.clear()
        sf._log_secrets.update(self._secrets)
        shutil.rmtree(self.dir, ignore_errors=True)

    def read(self):
        with open(sf.LOG_FILE, encoding="utf-8") as f:
            return f.read()


class LogFileTest(LogFixture):
    def test_event_is_written_with_a_timestamp(self):
        sf.log_event("launch 2.9.5")
        self.assertRegex(self.read(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d launch 2\.9\.5$")

    def test_log_redacts_secret_email_and_paths(self):
        sf.remember_secret("KEY-1234-5678")
        with mock.patch.dict(os.environ, {"USERPROFILE": HOME, "USERNAME": USER}):
            sf.log_event(f"key KEY-1234-5678 for alice@example.com at {HOME}\\x.txt")
        log = self.read()
        for leaked in ("KEY-1234", "alice@example.com", USER):
            self.assertNotIn(leaked, log)
        self.assertIn("[redacted]", log)
        self.assertIn("<email>", log)

    def test_rotation_keeps_one_previous_file(self):
        sf.LOG_MAX_BYTES = 1
        sf.log_event("one")
        sf.log_event("two")
        self.assertTrue(os.path.exists(sf.LOG_FILE + ".1"))
        with open(sf.LOG_FILE + ".1", encoding="utf-8") as f:
            self.assertIn("one", f.read())
        self.assertIn("two", self.read())

    def test_diagnostics_text_has_version_gpu_and_recent_actions(self):
        sf.log_event("boost start plan=1 gm=1 close=3")
        text = sf.diagnostics_text("RTX 4060 Laptop + Intel UHD")
        self.assertIn(sf.APP_VERSION, text)
        self.assertIn("GPU RTX 4060 Laptop + Intel UHD", text)
        self.assertIn("boost start plan=1 gm=1 close=3", text)
        self.assertIn("RECENT LOG", text)

    def test_diagnostics_text_without_a_log(self):
        text = sf.diagnostics_text()
        self.assertIn("(no entries yet)", text)
        self.assertIn("GPU UNKNOWN", text)

    def test_diagnostics_text_keeps_actions_across_rotation(self):
        sf.LOG_MAX_BYTES = 1
        sf.log_event("older action")
        sf.log_event("newest action")        # the first line is now in spaceflex.log.1
        text = sf.diagnostics_text()
        self.assertIn("older action", text)
        self.assertIn("newest action", text)

    def test_username_cannot_rewrite_the_fixed_header(self):
        with mock.patch.dict(os.environ, {"USERNAME": "admin", "USERPROFILE": HOME}):
            text = sf.diagnostics_text("RTX 4060")
        self.assertRegex(text, r"ADMIN (YES|NO)")
        self.assertIn("GPU RTX 4060", text)
        self.assertNotIn("<user> NO", text)
        self.assertNotIn(USER, text)          # CONFIG is still redacted

    def test_diagnostics_text_redacts_a_raw_line_written_by_something_else(self):
        # the copy path must redact on its own, not rely on log_event having done it
        sf.remember_secret("KEY-9999-8888")
        with open(sf.LOG_FILE, "w", encoding="utf-8") as f:
            f.write(f"raw KEY-9999-8888 alice@example.com {HOME}\\notes.txt\n")
        with mock.patch.dict(os.environ, {"USERPROFILE": HOME, "USERNAME": USER}):
            text = sf.diagnostics_text()
        for leaked in ("KEY-9999", "alice@example.com", USER):
            self.assertNotIn(leaked, text)
        self.assertIn("[redacted]", text)


class CrashHookTest(LogFixture):
    def test_uncaught_and_thread_exceptions_reach_the_log(self):
        saved = (sys.excepthook, threading.excepthook,
                 sf.sys.__excepthook__, sf.threading.__excepthook__)
        try:
            with mock.patch.object(sf.sys, "__excepthook__", lambda *a: None), \
                    mock.patch.object(sf.threading, "__excepthook__", lambda *a: None):
                sf.install_crash_log()
                try:
                    raise ValueError(f"main boom at {HOME}")
                except ValueError:
                    sf.sys.excepthook(*sys.exc_info())
                sf.threading.excepthook(types.SimpleNamespace(
                    exc_type=RuntimeError, exc_value=RuntimeError("worker boom"),
                    exc_traceback=None, thread=types.SimpleNamespace(name="scan")))
        finally:
            sys.excepthook, threading.excepthook = saved[0], saved[1]
            sf.sys.__excepthook__, sf.threading.__excepthook__ = saved[2], saved[3]
        log = self.read()
        # the exact prefixes prove each hook ran, not just that some crash was logged
        self.assertIn("CRASH: Traceback", log)
        self.assertIn("ValueError: main boom", log)
        self.assertIn("CRASH in scan: RuntimeError: worker boom", log)
        self.assertNotIn(USER, log)
        self.assertNotIn("Alice_Builds", log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
