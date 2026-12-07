"""Headless checks for crash recovery: the undo offer and the journal's own limits.

The recovery path is what runs when a previous session never reached RESTORE. These tests
drive its real methods with `active_power_plan`/`game_mode_state` faked and `JOURNAL_FILE`
pointed at a temp file, so no window is created and no power plan or registry value is read
or written.
"""
import json
import time
import unittest

import spaceflex as sf
from test_undo_journal import GUID_BALANCED, JournalBase

GUID_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


class CrashRecoveryTest(JournalBase):
    def setUp(self):
        super().setUp()
        self.offers = []
        self.app.undo_badge = lambda entry, text=None: self.offers.append((entry, text))

    def offered(self):
        return self.offers[-1]

    def test_offer_appears_when_windows_still_differs(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        entry = sf.load_journal()[0]
        self.app._pending_undo_done((entry, GUID_HIGH, False))
        self.assertEqual(self.offered()[0]["id"], entry_id)
        self.assertEqual(self.offered()[1], "LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO")
        self.assertEqual([e["id"] for e in sf.load_journal()], [entry_id])

    def test_offer_appears_for_a_game_mode_only_difference(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                   {"kind": "game_mode", "was": False, "to": True}])
        entry = sf.load_journal()[0]
        # the plan already matches the record again, the Game Mode value does not
        self.app._pending_undo_done((entry, GUID_BALANCED, True))
        self.assertEqual(self.offered()[0]["id"], entry_id)
        self.assertEqual(len(sf.load_journal()), 1)

    def test_record_is_dropped_when_windows_already_matches_it(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                   {"kind": "game_mode", "was": False, "to": True}])
        entry = sf.load_journal()[0]
        self.app._pending_undo_done((entry, GUID_BALANCED, False))
        self.assertEqual(sf.load_journal(), [])
        self.assertEqual(self.offered(), (None, None))
        self.assertNotIn(entry_id, [e["id"] for e in sf.load_journal()])

    def test_no_offer_and_no_change_with_an_empty_journal(self):
        self.assertIsNone(sf.App._pending_undo_scan())
        self.app._pending_undo_done(None)
        self.assertEqual(self.offers, [])
        self.assertEqual(sf.load_journal(), [])

    def test_scan_reads_the_newest_entry_and_the_live_state(self):
        old = sf.journal_add([{"kind": "power_plan", "was": GUID_HIGH}])
        new = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        entry, plan, gm = sf.App._pending_undo_scan()
        self.assertEqual(entry["id"], new)
        self.assertNotEqual(entry["id"], old)
        self.assertEqual(plan, GUID_BALANCED)
        self.assertIs(gm, False)

    def test_check_pending_undo_scans_on_the_worker(self):
        calls = []
        self.app.background_scan = lambda kind, work, done, **kw: calls.append((kind, work, done))
        self.app.check_pending_undo()
        self.assertEqual(len(calls), 1)
        kind, work, done = calls[0]
        self.assertEqual(kind, "undo")
        self.assertIs(work, sf.App._pending_undo_scan)
        self.assertEqual(done, self.app._pending_undo_done)

    def test_entries_past_the_age_limit_are_pruned(self):
        now = time.time()
        stale = {"id": "stale", "ts": now - (sf.JOURNAL_DAYS + 1) * 86400, "app": "x",
                 "items": [{"kind": "power_plan", "was": GUID_BALANCED}]}
        fresh = {"id": "fresh", "ts": now, "app": "x",
                 "items": [{"kind": "power_plan", "was": GUID_BALANCED}]}
        sf.save_journal([stale, fresh])
        new_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        ids = [e["id"] for e in sf.load_journal()]
        self.assertNotIn("stale", ids)
        self.assertIn("fresh", ids)
        self.assertEqual(ids[-1], new_id)

    def test_entries_past_the_count_limit_are_pruned_oldest_first(self):
        now = time.time()
        entries = [{"id": f"e{i}", "ts": now - i, "app": "x",
                    "items": [{"kind": "power_plan", "was": GUID_BALANCED}]}
                   for i in range(sf.JOURNAL_MAX + 1)]
        sf.save_journal(entries)
        new_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        kept = sf.load_journal()
        self.assertEqual(len(kept), sf.JOURNAL_MAX)
        self.assertEqual(kept[-1]["id"], new_id)
        self.assertNotIn("e0", [e["id"] for e in kept])
        self.assertNotIn("e1", [e["id"] for e in kept])

    def test_load_journal_never_raises_on_junk(self):
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(sf.load_journal(), [])
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            json.dump({"not": "a list"}, f)
        self.assertEqual(sf.load_journal(), [])
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            json.dump([{"id": "keep"}, "junk", 3, None], f)
        self.assertEqual([e["id"] for e in sf.load_journal()], ["keep"])


if __name__ == "__main__":
    unittest.main()
