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

    def test_common_word_username_does_not_mangle_actions(self):
        # a Windows account called "Plan" must not rewrite POWER PLAN OK
        with mock.patch.dict(os.environ, {"USERNAME": "Plan"}):
            text = sf.redact("POWER PLAN OK  GAME MODE ON")
        self.assertEqual(text, "POWER PLAN OK  GAME MODE ON")

    def test_profile_name_with_a_space_is_redacted(self):
        blank = {"USERPROFILE": "", "APPDATA": "", "LOCALAPPDATA": "", "TEMP": "",
                 "TMP": ""}
        with mock.patch.dict(os.environ, blank):
            out = sf.redact(r"opened C:\Users\John Smith\notes.txt")
        self.assertEqual(out, r"opened C:\Users\<user>\notes.txt")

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


class ReportSplitTest(LogFixture):
    """Header, recent-log and compose are separate; redaction happens only in compose."""

    def test_header_is_fixed_text_and_never_carries_the_log(self):
        header = sf.diagnostics_header("RTX 4060")
        self.assertIn(sf.APP_VERSION, header)
        self.assertIn("GPU RTX 4060", header)
        self.assertRegex(header, r"ADMIN (YES|NO)")
        self.assertNotIn("RECENT LOG", header)
        self.assertNotIn(sf.CONFIG_DIR, header)

    def test_compose_redacts_only_the_body_and_never_the_header(self):
        report = sf.compose_diagnostics("HEAD alice@example.com", "body bob@example.com")
        self.assertEqual(report, "HEAD alice@example.com\nbody <email>")

    def test_recent_log_is_raw_and_compose_is_where_redaction_happens(self):
        sf.remember_secret("KEY-7777-1111")
        with open(sf.LOG_FILE, "w", encoding="utf-8") as f:
            f.write(f"raw KEY-7777-1111 alice@example.com at {HOME}\\notes.txt\n")
        section = sf.diagnostics_recent_log()
        self.assertIn("RECENT LOG", section)
        self.assertIn(sf.CONFIG_DIR, section)
        self.assertIn("KEY-7777-1111", section)      # untouched until composition
        report = sf.compose_diagnostics("HEADER", section)
        self.assertTrue(report.startswith("HEADER\n"))
        for leaked in ("KEY-7777", "alice@example.com"):
            self.assertNotIn(leaked, report)
        self.assertIn("[redacted]", report)

    def test_diagnostics_text_is_header_plus_redacted_recent_log(self):
        with mock.patch.object(sf, "diagnostics_header", return_value="HEAD") as header, \
                mock.patch.object(sf, "diagnostics_recent_log",
                                  return_value="body alice@example.com") as recent:
            text = sf.diagnostics_text("RTX 4060")
        header.assert_called_once_with("RTX 4060")
        recent.assert_called_once_with()
        self.assertEqual(text, "HEAD\nbody <email>")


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


class FakeLabel:
    def __init__(self):
        self.text = ""
        self.color = None

    def configure(self, **kw):
        self.text = kw.get("text", self.text)
        self.color = kw.get("text_color", self.color)


class CopyDiagnosticsTest(unittest.TestCase):
    def app(self, clipboard):
        app = types.SimpleNamespace(diag_lbl=FakeLabel(), _gpu_label="RTX 4060",
                                    _diag_after=None, after=lambda ms, cb: 7,
                                    after_cancel=lambda handle: None, **clipboard)
        app._flash_diag = lambda text, color: sf.App._flash_diag(app, text, color)
        app._reset_diag_label = lambda: sf.App._reset_diag_label(app)
        return app

    def test_copy_puts_the_redacted_report_on_the_clipboard(self):
        held = {}
        app = self.app({"clipboard_clear": lambda: held.update(cleared=True),
                        "clipboard_append": lambda text: held.update(text=text)})
        with mock.patch.object(sf, "diagnostics_text", return_value="REPORT") as build, \
                mock.patch.object(sf, "log_event") as logged:
            sf.App.copy_diagnostics(app)
        build.assert_called_once_with("RTX 4060")
        self.assertTrue(held["cleared"])
        self.assertEqual(held["text"], "REPORT")
        logged.assert_called_once_with("diagnostics copied")
        self.assertEqual(app.diag_lbl.text, "COPIED TO CLIPBOARD")
        self.assertEqual(app._diag_after, 7)

    def test_clipboard_failure_is_shown_and_then_resets(self):
        def boom():
            raise sf.tk.TclError("no clipboard")
        app = self.app({"clipboard_clear": boom, "clipboard_append": lambda text: None})
        sf.App.copy_diagnostics(app)
        self.assertEqual(app.diag_lbl.text, "CLIPBOARD UNAVAILABLE")
        self.assertEqual(app._diag_after, 7)      # the reset timer is still scheduled

    def test_last_gpu_is_remembered_for_the_next_report(self):
        app = types.SimpleNamespace(settings={}, gpu_lbl=FakeLabel(), _gpu_label="UNKNOWN")
        with mock.patch.object(sf, "save_settings") as saved:
            sf.App._show_gpu(app, "RTX 4060")
        self.assertEqual(app._gpu_label, "RTX 4060")
        self.assertEqual(app.gpu_lbl.text, "RTX 4060")
        saved.assert_called_once_with({"gpu": "RTX 4060"})

    def test_gpu_is_persisted_where_the_next_launch_reads_it(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = (sf.CONFIG_DIR, sf.SETTINGS_FILE)
            sf.CONFIG_DIR = folder
            sf.SETTINGS_FILE = os.path.join(folder, "settings.json")
            try:
                app = types.SimpleNamespace(settings={}, gpu_lbl=FakeLabel(),
                                            _gpu_label="UNKNOWN")
                sf.App._show_gpu(app, "RX 7900 XTX")
                self.assertEqual(sf.load_settings()["gpu"], "RX 7900 XTX")
            finally:
                sf.CONFIG_DIR, sf.SETTINGS_FILE = saved


if __name__ == "__main__":
    unittest.main(verbosity=2)
