"""Headless checks for the undo journal and the ACTIVATE/RESTORE ordering.

JournalBase (test_support.py) sends every config path to a temp dir and fakes powercfg, the
Game Mode registry write, the process scan and the 3 s measurement; threads run inline, so
the ordering assertions are exact rather than racy. No window is created.
"""
import os
import unittest
from unittest import mock

import spaceflex as sf
from test_support import GUID_BALANCED, JournalBase


class IsolationTest(JournalBase):
    def test_every_config_file_points_into_the_temp_dir(self):
        self.assertTrue(sf.CONFIG_DIR.startswith(self.dir))
        for name in ("JOURNAL_FILE", "PROFILE_FILE", "LOG_FILE", "SETTINGS_FILE"):
            path = getattr(sf, name, None)
            if path:
                self.assertTrue(path.startswith(self.dir), f"{name} escapes: {path}")

    def test_logging_works_and_writes_only_inside_the_temp_dir(self):
        if not hasattr(sf, "log_event"):
            self.skipTest("this build has no local log")
        sf.log_event("isolation probe")
        with open(sf.LOG_FILE, encoding="utf-8") as f:
            self.assertIn("isolation probe", f.read())


class JournalOrderTest(JournalBase):
    def test_the_record_is_on_disk_before_the_first_change(self):
        seen = []
        real_plan = sf.set_high_performance
        real_gm = sf.set_windows_game_mode

        def plan():
            seen.append(self.journal())
            return real_plan()

        def gm(on):
            seen.append(self.journal())
            return real_gm(on)

        with mock.patch.object(sf, "set_high_performance", plan), \
                mock.patch.object(sf, "set_windows_game_mode", gm):
            self.app.start_boost(plan=True, gm=True, close=set())

        self.assertEqual(len(seen), 2)
        for at_change in seen:                      # both writes already had a full record
            self.assertEqual(len(at_change), 1)
            items = at_change[0]["items"]
            self.assertEqual([i["kind"] for i in items], ["power_plan", "game_mode"])
            self.assertEqual(items[0]["was"], GUID_BALANCED)
            self.assertIs(items[1]["was"], False)
        self.assertTrue(self.app.journal_id)
        self.assertFalse(self.app._journal_failed)
        self.assertEqual(len(self.journal()), 1)    # kept for RESTORE
        self.assertIn("POWER PLAN OK", self.app.notes[-1])

    def test_nothing_selected_writes_no_record_and_no_change(self):
        self.app.start_boost(plan=False, gm=False, close=set())
        self.assertEqual(self.journal(), [])
        self.assertEqual(self.app.notes, ["NOTHING SELECTED"])
        self.assertEqual(self.changes, [])


class PartialRestoreTest(JournalBase):
    def test_only_restored_items_leave_the_record(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                   {"kind": "game_mode", "was": False, "to": True}])
        self.assertTrue(entry_id)
        self.app._boost_gen = 5
        with mock.patch.object(sf, "set_windows_game_mode", lambda v: False):
            self.app._restore_worker(5, {"plan": GUID_BALANCED, "gm": True, "gm_val": False},
                                     entry_id)

        self.assertEqual(self.app.notes[-1],
                         "RESTORED POWER PLAN   |   COULD NOT RESTORE GAME MODE")
        entries = self.journal()
        self.assertEqual(len(entries), 1)
        self.assertEqual([i["kind"] for i in entries[0]["items"]], ["game_mode"])
        self.assertEqual([i["kind"] for i in self.app.badges[-1]["items"]], ["game_mode"])

        # retrying finishes the leftover item and clears the record and the offer
        with mock.patch.object(sf, "set_windows_game_mode", lambda v: True):
            self.app._restore_worker(5, {"plan": None, "gm": True, "gm_val": False}, entry_id)
        self.assertEqual(self.journal(), [])
        self.assertIsNone(self.app.badges[-1])
        self.assertEqual(self.app.notes[-1], "RESTORED GAME MODE")

    def test_a_restore_with_no_record_still_reports_and_changes_nothing(self):
        self.app._restore_worker(0, {"plan": GUID_BALANCED, "gm": False, "gm_val": None}, None)
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN")
        self.assertEqual(self.journal(), [])


class RestoreCancelTest(JournalBase):
    def test_a_superseded_boost_applies_nothing(self):
        self.app._boost_gen = 3                     # RESTORE already bumped past this boost
        self.app._boost(2, True, True, set(), None, None, None, tries=45)
        self.assertEqual(self.changes, [])
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.app.bench, [])

    def test_restore_during_the_measure_stops_the_report_and_launch(self):
        def sleep(_seconds):
            self.app._boost_gen += 1                # exactly what RESTORE does mid-boost

        with mock.patch.object(sf.time, "sleep", sleep):
            self.app._boost(self.app._boost_gen, True, True, set(), r"C:\game.exe",
                            None, None, tries=45)

        self.assertEqual(self.changes, ["plan", ("game_mode", True)])
        # the applied tweaks stay applied, but the cancelled boost reports nothing and the
        # game is never launched over the top of the restore
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.app.bench, [])

    def test_restore_bumps_the_generation_and_clears_what_a_boost_took(self):
        self.app.prev_plan = GUID_BALANCED
        self.app.prev_game_mode = False
        self.app._gm_saved = True
        self.app.journal_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                              {"kind": "game_mode", "was": False, "to": True}])
        in_flight = self.app._boost_gen
        self.app.restore()

        self.assertGreater(self.app._boost_gen, in_flight)
        self.assertEqual(self.app.game_status.text, "RESTORING...")
        self.assertIsNone(self.app.prev_plan)
        self.assertFalse(self.app._gm_saved)
        self.assertIsNone(self.app.journal_id)
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN   |   RESTORED GAME MODE")
        self.assertEqual(self.journal(), [])

        # a boost that was already in flight keeps its old generation and must not re-apply
        self.changes.clear()
        self.app._boost(in_flight, True, True, set(), None, None, None, tries=45)
        self.assertEqual(self.changes, [])

    def test_restore_with_nothing_to_undo_only_reports(self):
        self.app.restore()
        self.assertEqual(self.app.game_status.text, "NOTHING TO RESTORE")
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.journal(), [])


if __name__ == "__main__":
    unittest.main()
