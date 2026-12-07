"""Headless checks for the stored-license gate and its legacy migration.

license.json is user-editable, so the gate is tested the way an attacker sees it: forged
timestamps, tampered signed records, and unsigned records from older builds. Every path is
redirected to a temp dir, the network is a stub, and threads run inline. No window opens and
no real license is read.
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import spaceflex as sf
from test_support import InlineThreading

NOW = 1_800_000_000          # fixed clock: any date after 2027 works


class FrozenClock:
    """The one time function these paths use, frozen so the windows are exact."""

    def __init__(self, now=NOW):
        self.now = now

    def time(self):
        return self.now


class LicenseApp:
    """The real access/check methods on a stand-in with no Tk window."""

    def __init__(self, lic):
        self.lic = lic
        self.access = "trial"
        self.trial_start = NOW
        self.trial_seen = NOW

    def __getattr__(self, name):
        raise AttributeError(name)

    def safe_after(self, func):
        func()
        return True

    def refresh_access(self):
        pass


for _name in ("compute_access", "trial_days_left", "check_license", "_check_worker",
              "_check_done"):
    setattr(LicenseApp, _name, getattr(sf.App, _name))


class RemoveLicenseApp:
    """The real remove_license() with labels and a refresh counter standing in for Tk."""

    def __init__(self, lic):
        self.lic = lic
        self.lic_entry = mock.Mock()
        self.lic_status = mock.Mock()
        self.lic_notice = mock.Mock()
        self.refreshed = 0

    def refresh_access(self):
        self.refreshed += 1


RemoveLicenseApp.remove_license = sf.App.remove_license


class ActivateApp:
    """The real _lic_done() with labels and a refresh counter standing in for Tk."""

    def __init__(self, lic):
        self.lic = lic
        self.lic_btn = mock.Mock()
        self.lic_status = mock.Mock()
        self.lic_notice = mock.Mock()
        self.refreshed = 0

    def refresh_access(self):
        self.refreshed += 1


ActivateApp._lic_done = sf.App._lic_done


class LicenseGateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_license_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.clock = FrozenClock()
        patches = [
            mock.patch.object(sf, "CONFIG_DIR", self.dir),
            mock.patch.object(sf, "LICENSE_FILE", os.path.join(self.dir, "license.json")),
            mock.patch.object(sf, "threading", InlineThreading(threading)),
            mock.patch.object(sf, "time", self.clock),
            mock.patch.dict(sf.LICENSE_CONFIG, {
                "product_id": "test-product",
                "product_permalink": "",
                "store_url": "",
                "trial_days": 14,
                "recheck_days": 7,
                "dev_tools": False,
            }),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_license(self, data):
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def read_license(self):
        with open(sf.LICENSE_FILE, encoding="utf-8") as f:
            return json.load(f)

    def stub_verify(self, result, email=""):
        calls = []

        def fake(key):
            calls.append(key)
            return result, "stub", email

        patcher = mock.patch.object(sf, "verify_license", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_a_forged_future_validation_does_not_unlock_premium(self):
        self.write_license({"key": "FAKE-0000", "valid": True, "validated_at": 9999999999})
        calls = self.stub_verify(False)
        lic = sf.load_license()
        self.assertFalse(lic.get("valid"))
        self.assertEqual(lic.get("validated_at"), 0)
        app = LicenseApp(lic)
        self.assertNotEqual(app.compute_access(), "licensed")
        app.check_license()
        self.assertEqual(calls, ["FAKE-0000"], "the forged record must face a real verify")
        self.assertNotEqual(app.compute_access(), "licensed")

    def test_a_non_numeric_timestamp_is_rejected_without_raising(self):
        self.write_license({"key": "K", "valid": True, "validated_at": "tomorrow"})
        lic = sf.load_license()
        self.assertFalse(lic.get("valid"))
        self.assertEqual(lic.get("validated_at"), 0)
        calls = self.stub_verify(True, "buyer@example.com")
        app = LicenseApp(lic)
        self.assertNotEqual(app.compute_access(), "licensed")
        app.check_license()
        self.assertEqual(calls, ["K"])
        self.assertEqual(app.compute_access(), "licensed", "a real key repairs the record")

    def test_a_signed_record_round_trips_and_strips_private_flags(self):
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW, "email": "e",
                         "_signed": False, "_legacy": True})
        raw = self.read_license()
        self.assertIn("sig", raw)
        self.assertNotIn("_signed", raw)
        self.assertNotIn("_legacy", raw)
        lic = sf.load_license()
        self.assertTrue(lic["_signed"])
        self.assertFalse(lic["_legacy"])
        self.assertEqual(LicenseApp(lic).compute_access(), "licensed")

    def test_tampering_with_a_signed_record_is_rejected(self):
        sf.save_license({"key": "K", "valid": False, "validated_at": NOW})
        raw = self.read_license()
        raw["valid"] = True
        self.write_license(raw)
        self.assertEqual(sf.load_license(), {})
        self.assertNotEqual(LicenseApp({}).compute_access(), "licensed")

    def test_a_record_with_a_wrong_signature_is_not_kept(self):
        self.write_license({"key": "K", "valid": True, "validated_at": NOW, "sig": "0" * 64})
        self.assertEqual(sf.load_license(), {})

    def test_a_non_string_signature_is_tampering_not_legacy(self):
        for bad in (0, None, {}, [], True):
            self.write_license({"key": "K", "valid": True, "validated_at": NOW, "sig": bad})
            self.assertEqual(sf.load_license(), {}, repr(bad))

    def test_a_non_ascii_signature_is_rejected_without_raising(self):
        for bad in ("é", "🙂", "\ud800"):
            self.write_license({"key": "K", "valid": True, "validated_at": NOW, "sig": bad})
            self.assertEqual(sf.load_license(), {}, repr(bad))

    def test_the_record_version_is_signed(self):
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW})
        raw = self.read_license()
        raw["v"] = sf.LICENSE_RECORD_VERSION + 1
        self.write_license(raw)
        self.assertEqual(sf.load_license(), {})

    def test_a_legacy_record_inside_the_window_works_then_verifies_once(self):
        self.write_license({"key": "OLD-KEY", "valid": True, "validated_at": NOW - 86400,
                            "email": "old@example.com"})
        lic = sf.load_license()
        self.assertTrue(lic["_legacy"])
        self.assertFalse(lic["_signed"])
        app = LicenseApp(lic)
        self.assertEqual(app.compute_access(), "licensed")
        calls = self.stub_verify(True, "old@example.com")
        app.check_license()
        self.assertEqual(calls, ["OLD-KEY"])
        self.assertIn("sig", self.read_license())
        reloaded = sf.load_license()
        self.assertTrue(reloaded["_signed"])
        self.assertEqual(LicenseApp(reloaded).compute_access(), "licensed")

    def test_a_legacy_record_past_the_window_stops_granting_premium(self):
        self.write_license({"key": "OLD", "valid": True,
                            "validated_at": NOW - (sf.LEGACY_LICENSE_DAYS + 1) * 86400})
        self.assertEqual(LicenseApp(sf.load_license()).compute_access(), "trial")

    def test_a_legacy_record_past_the_window_can_recover_with_one_verify(self):
        self.write_license({"key": "OLD", "valid": True,
                            "validated_at": NOW - (sf.LEGACY_LICENSE_DAYS + 1) * 86400})
        app = LicenseApp(sf.load_license())
        self.assertEqual(app.compute_access(), "trial")
        calls = self.stub_verify(True)
        app.check_license()
        self.assertEqual(calls, ["OLD"])
        self.assertEqual(app.compute_access(), "licensed")

    def test_legacy_records_stop_working_after_the_fixed_cutoff(self):
        self.clock.now = sf.LEGACY_LICENSE_UNTIL + 1
        self.write_license({"key": "OLD", "valid": True, "validated_at": NOW})
        app = LicenseApp(sf.load_license())
        self.assertNotEqual(app.compute_access(), "licensed")
        calls = self.stub_verify(True)
        app.check_license()
        self.assertEqual(calls, ["OLD"])
        self.assertEqual(app.compute_access(), "licensed", "one online check recovers it")

    def test_a_rolled_back_clock_does_not_revive_the_legacy_window(self):
        self.write_license({"key": "OLD", "valid": True, "validated_at": NOW})
        app = LicenseApp(sf.load_license())
        app.trial_seen = sf.LEGACY_LICENSE_UNTIL + 1   # this PC has seen the far side
        self.clock.now = NOW                          # attacker winds the clock back
        self.assertNotEqual(app.compute_access(), "licensed")

    def test_offline_keeps_a_legacy_record_working_inside_the_window(self):
        self.write_license({"key": "OLD", "valid": True, "validated_at": NOW - 86400})
        app = LicenseApp(sf.load_license())
        calls = self.stub_verify(None)
        app.check_license()
        self.assertEqual(calls, ["OLD"])
        self.assertEqual(app.compute_access(), "licensed")
        self.assertNotIn("sig", self.read_license(), "offline must not rewrite the record")

    def test_an_online_rejection_drops_a_legacy_record(self):
        self.write_license({"key": "DEAD", "valid": True, "validated_at": NOW - 86400})
        app = LicenseApp(sf.load_license())
        self.stub_verify(False)
        app.check_license()
        self.assertNotEqual(app.compute_access(), "licensed")
        raw = self.read_license()
        self.assertTrue(raw.get("sig"), "the rejection is written signed")
        self.assertFalse(raw.get("valid"))

    def test_a_signed_future_timestamp_forces_a_recheck_instead_of_unlocking(self):
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW + 3600})
        lic = sf.load_license()
        self.assertTrue(lic["_signed"], "an authentic record keeps its key")
        self.assertFalse(lic["valid"])
        self.assertEqual(lic["validated_at"], 0)
        app = LicenseApp(lic)
        self.assertNotEqual(app.compute_access(), "licensed")
        calls = self.stub_verify(True)
        app.check_license()
        self.assertEqual(calls, ["K"])
        self.assertEqual(app.compute_access(), "licensed")

    def test_a_small_clock_skew_is_not_treated_as_forgery(self):
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW + 60})
        lic = sf.load_license()
        self.assertTrue(lic["_signed"])
        self.assertTrue(lic["valid"])
        self.assertEqual(LicenseApp(lic).compute_access(), "licensed")

    def test_check_license_skips_a_fresh_signed_record(self):
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW})
        app = LicenseApp(sf.load_license())
        calls = self.stub_verify(True)
        app.check_license()
        self.assertEqual(calls, [])

    def test_check_license_rechecks_an_old_signed_record(self):
        sf.save_license({"key": "K", "valid": True,
                         "validated_at": NOW - (sf.LICENSE_CONFIG["recheck_days"] + 1) * 86400})
        app = LicenseApp(sf.load_license())
        calls = self.stub_verify(True)
        app.check_license()
        self.assertEqual(calls, ["K"])
        self.assertEqual(app.compute_access(), "licensed")

    def test_test_keys_stay_blocked_without_dev_tools(self):
        sf.save_license({"key": "TEST-AAAA", "valid": True, "validated_at": NOW})
        self.assertNotEqual(LicenseApp(sf.load_license()).compute_access(), "licensed")

    def test_the_dev_flag_is_ignored_in_a_licensed_build(self):
        with mock.patch("sys.argv", ["spaceflex.py", "--dev"]):
            self.assertFalse(sf.devtools_enabled(), "a sold build must not honor --dev")
        sf.save_license({"key": "TEST-AAAA", "valid": True, "validated_at": NOW})
        app = LicenseApp(sf.load_license())
        with mock.patch("sys.argv", ["spaceflex.py", "--dev"]):
            self.assertNotEqual(app.compute_access(), "licensed",
                                "TEST- keys must not unlock a licensed build via --dev")

    def test_the_dev_flag_still_works_before_product_config(self):
        with mock.patch.dict(sf.LICENSE_CONFIG, {"product_id": "", "product_permalink": ""}), \
                mock.patch("sys.argv", ["spaceflex.py", "--dev"]):
            self.assertTrue(sf.devtools_enabled())

    def test_explicit_dev_tools_still_enable_test_keys_in_a_test_build(self):
        with mock.patch.dict(sf.LICENSE_CONFIG, {"dev_tools": True}):
            self.assertTrue(sf.devtools_enabled())
            sf.save_license({"key": "TEST-AAAA", "valid": True, "validated_at": NOW})
            self.assertEqual(LicenseApp(sf.load_license()).compute_access(), "licensed")

    def test_clearing_a_license_removes_the_backup_so_it_cannot_resurrect(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW + 1})
        self.assertTrue(os.path.exists(sf.LICENSE_FILE + ".bak"))
        sf.clear_license()
        self.assertFalse(os.path.exists(sf.LICENSE_FILE))
        self.assertFalse(os.path.exists(sf.LICENSE_FILE + ".bak"))
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(sf.load_license(), {})

    def test_a_stale_backup_cannot_restore_a_replaced_key(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW + 1})
        self.assertTrue(os.path.exists(sf.LICENSE_FILE + ".bak"))
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        sf.save_license({"key": "KEY-2", "valid": True, "validated_at": NOW})
        self.assertFalse(os.path.exists(sf.LICENSE_FILE + ".bak"))
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(sf.load_license(), {})

    def test_changing_the_key_removes_the_old_backup(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        sf.save_license({"key": "KEY-2", "valid": True, "validated_at": NOW})
        self.assertFalse(os.path.exists(sf.LICENSE_FILE + ".bak"))
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(sf.load_license(), {})

    def test_activating_a_new_key_removes_the_old_record_and_backup(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW + 1})
        app = ActivateApp(sf.load_license())
        with mock.patch.object(sf, "log_event", lambda *a: None), \
                mock.patch.object(sf, "remember_secret", lambda *a: None):
            app._lic_done("KEY-2", True, "ok", "buyer@example.com")
        self.assertEqual(self.read_license()["key"], "KEY-2")
        self.assertFalse(os.path.exists(sf.LICENSE_FILE + ".bak"))
        self.assertEqual(sf.load_license()["key"], "KEY-2")
        self.assertEqual(app.refreshed, 1)

    def test_activating_a_rejected_stored_key_clears_it(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        app = ActivateApp(sf.load_license())
        with mock.patch.object(sf, "log_event", lambda *a: None):
            app._lic_done("KEY-1", False, "bad", "")
        self.assertEqual(app.lic, {})
        self.assertEqual(sf.load_license(), {})
        self.assertFalse(os.path.exists(sf.LICENSE_FILE))
        self.assertEqual(app.refreshed, 1)

    def test_remove_license_deletes_every_copy(self):
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW})
        sf.save_license({"key": "KEY-1", "valid": True, "validated_at": NOW + 1})
        app = RemoveLicenseApp(sf.load_license())
        with mock.patch.object(sf.messagebox, "askyesno", lambda *a, **k: True):
            app.remove_license()
        self.assertEqual(sf.load_license(), {})
        self.assertFalse(os.path.exists(sf.LICENSE_FILE))
        self.assertFalse(os.path.exists(sf.LICENSE_FILE + ".bak"))
        app.lic_entry.delete.assert_called_once_with(0, "end")
        self.assertEqual(app.refreshed, 1)

    def test_a_deeply_nested_file_does_not_stop_launch(self):
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("[" * 100000 + "]" * 100000)
        self.assertEqual(sf.load_license(), {})

    def test_saving_over_a_deeply_nested_file_does_not_raise(self):
        with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
            f.write("[" * 100000 + "]" * 100000)
        sf.save_license({"key": "K", "valid": True, "validated_at": NOW})
        self.assertEqual(sf.load_license()["key"], "K")

    def test_load_license_never_raises_on_junk(self):
        for junk in ("not json", "[]", "null", '{"validated_at": {}}'):
            with open(sf.LICENSE_FILE, "w", encoding="utf-8") as f:
                f.write(junk)
            lic = sf.load_license()
            self.assertFalse(lic.get("valid"), junk)
            self.assertFalse(lic.get("key"), junk)


if __name__ == "__main__":
    unittest.main(verbosity=2)
