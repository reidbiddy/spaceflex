"""Headless checks for crash recovery: the undo offer, clicking it, and the journal's limits.

The recovery path is what runs when a previous session never reached RESTORE. JournalBase
(test_support.py) fakes the live plan and Game Mode value and points every config file at a
temp dir, so no window is created and no power plan or registry value is read or written.
"""
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import spaceflex as sf
from test_support import GUID_BALANCED, JournalBase, restore_calls

GUID_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


class CrashRecoveryTest(JournalBase):
    def offered(self):
        """What the offer is right now: the entry a click would use, and its label."""
        return self.app.undo_entry, self.app.undo_lbl.text

    def test_offer_appears_when_windows_still_differs(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        entry = self.journal()[0]
        self.app._pending_undo_done((entry, GUID_HIGH, False))
        offered, text = self.offered()
        self.assertEqual(offered["id"], entry_id)
        self.assertEqual(text, "LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO")
        self.assertEqual([e["id"] for e in self.journal()], [entry_id])

    def test_offer_appears_for_a_game_mode_only_difference(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                   {"kind": "game_mode", "was": False, "to": True}])
        entry = self.journal()[0]
        # the plan already matches the record again, the Game Mode value does not
        self.app._pending_undo_done((entry, GUID_BALANCED, True))
        offered, text = self.offered()
        self.assertEqual(offered["id"], entry_id)
        self.assertEqual(text, "LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO")
        self.assertEqual(len(self.journal()), 1)

    def test_record_is_dropped_when_windows_already_matches_it(self):
        sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                        {"kind": "game_mode", "was": False, "to": True}])
        entry = self.journal()[0]
        self.app._pending_undo_done((entry, GUID_BALANCED, False))
        self.assertEqual(self.journal(), [])
        self.assertIsNone(self.app.undo_entry)
        self.assertEqual(self.app.undo_lbl.text, "")

    def test_no_offer_and_no_change_with_an_empty_journal(self):
        self.assertIsNone(sf.App._pending_undo_scan())
        self.app._pending_undo_done(None)
        self.assertIsNone(self.app.undo_entry)
        self.assertEqual(self.app.undo_lbl.text, "")
        self.assertEqual(self.journal(), [])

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
        ids = [e["id"] for e in self.journal()]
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
        kept = self.journal()
        self.assertEqual(len(kept), sf.JOURNAL_MAX)
        self.assertEqual(kept[-1]["id"], new_id)
        self.assertNotIn("e0", [e["id"] for e in kept])
        self.assertNotIn("e1", [e["id"] for e in kept])

    def test_a_junk_timestamp_does_not_stop_a_new_record(self):
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            json.dump([{"id": "bad", "ts": "yesterday", "app": "x", "items": []}], f)
        new_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        self.assertTrue(new_id, "a hand-edited ts must not turn ACTIVATE into a traceback")
        self.assertEqual([e["id"] for e in self.journal()], [new_id])

    def test_load_journal_never_raises_on_junk(self):
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            f.write("not json")
        self.assertEqual(self.journal(), [])
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            json.dump({"not": "a list"}, f)
        self.assertEqual(self.journal(), [])
        with open(sf.JOURNAL_FILE, "w", encoding="utf-8") as f:
            json.dump([{"id": "keep"}, "junk", 3, None], f)
        self.assertEqual([e["id"] for e in self.journal()], ["keep"])


class UndoOfferClickTest(JournalBase):
    """Clicking the offer: undo_last_session rebuilds the undo from the record it was given."""

    def offer_from_live_state(self):
        """What the startup scan hands _pending_undo_done for the newest record."""
        self.app._pending_undo_done(sf.App._pending_undo_scan())

    def test_click_restores_the_newest_record_and_clears_it(self):
        older = sf.journal_add([{"kind": "power_plan", "was": GUID_HIGH}])
        newest = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                                 {"kind": "game_mode", "was": False, "to": True}])
        # Windows is still where the crashed ACTIVATE left it: High Performance, Game Mode on
        with mock.patch.object(sf, "active_power_plan", lambda: (GUID_HIGH, "High performance")), \
                mock.patch.object(sf, "game_mode_state", lambda: True):
            self.offer_from_live_state()
        self.assertEqual(self.app.undo_entry["id"], newest)
        self.assertEqual(self.app.undo_lbl.text, "LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO")

        with restore_calls() as calls:
            before = self.app._boost_gen
            self.app.undo_last_session()

        # both values come out of the offered record, not from anything remembered in memory
        self.assertEqual(calls, [("powercfg", "/setactive", GUID_BALANCED),
                                 ("game_mode", False)])
        self.assertGreater(self.app._boost_gen, before)
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN   |   RESTORED GAME MODE")
        self.assertIn("RESTORING...", self.app.undo_lbl.history)   # feedback when clicked
        self.assertEqual(self.app.undo_lbl.text, "")
        self.assertIsNone(self.app.undo_entry)
        self.assertIsNone(self.app.badges[-1])
        # only the clicked record is gone; the older pending session is still on the books
        self.assertEqual([e["id"] for e in self.journal()], [older])

    def test_plan_only_click_touches_only_the_plan_and_is_counted_in_flight(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        with mock.patch.object(sf, "active_power_plan",
                               lambda: (GUID_HIGH, "High performance")):
            self.offer_from_live_state()
        self.assertEqual(self.app.undo_entry["id"], entry_id)
        seen, gm_calls = [], []

        def powercfg(*args):
            seen.append((args, self.app.undo_lbl.text, self.app._boost_active))
            return SimpleNamespace(returncode=0)

        with mock.patch.object(sf, "powercfg", powercfg), \
                mock.patch.object(sf, "set_windows_game_mode",
                                 lambda v: gm_calls.append(v) or True):
            self.app.undo_last_session()

        # one plan write, with the feedback already up and the click counted in flight
        self.assertEqual(seen, [(('/setactive', GUID_BALANCED), "RESTORING...", 1)])
        self.assertEqual(gm_calls, [])                  # nothing to put back for Game Mode
        self.assertEqual(self.app.notes[-1], "RESTORED POWER PLAN")
        self.assertEqual(self.app._boost_active, 0)      # released when the click finishes
        self.assertEqual(self.journal(), [])
        self.assertEqual(self.app.undo_lbl.text, "")

    def test_click_sets_game_mode_back_on_when_the_record_says_it_was_on(self):
        entry_id = sf.journal_add([{"kind": "game_mode", "was": True, "to": True}])
        # Game Mode is off now (the user turned it off after the crash), so the record differs
        self.offer_from_live_state()
        self.assertEqual(self.app.undo_entry["id"], entry_id)
        with restore_calls() as calls:
            self.app.undo_last_session()
        self.assertEqual(calls, [("game_mode", True)])
        self.assertEqual(self.journal(), [])
        self.assertEqual(self.app.undo_lbl.text, "")

    def test_a_record_with_no_previous_game_mode_value_deletes_it(self):
        entry_id = sf.journal_add([{"kind": "game_mode", "was": None, "to": True}])
        with mock.patch.object(sf, "game_mode_state", lambda: True):
            self.offer_from_live_state()
        self.assertEqual(self.app.undo_entry["id"], entry_id)
        with restore_calls() as calls:
            self.app.undo_last_session()
        self.assertEqual(calls, [("game_mode", None)])   # delete, not a new value
        self.assertEqual(self.journal(), [])
        self.assertEqual(self.app.undo_lbl.text, "")
        self.assertEqual(self.app.notes[-1], "RESTORED GAME MODE")

    def failed_click(self):
        """Seed a plan+Game Mode crash record, offer it, click once with Game Mode failing.

        Returns the leftover entry the offer now points at, so both the failure case and
        the retry case start from what the app itself produced.
        """
        sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED},
                        {"kind": "game_mode", "was": False, "to": True}])
        with mock.patch.object(sf, "active_power_plan", lambda: (GUID_HIGH, "High performance")), \
                mock.patch.object(sf, "game_mode_state", lambda: True):
            self.offer_from_live_state()
        with restore_calls(gm_ok=False) as calls:
            self.app.undo_last_session()
        self.assertEqual(calls, [("powercfg", "/setactive", GUID_BALANCED),
                                 ("game_mode", False)])
        # the half that went back leaves the record; the half that did not stays on offer
        leftover = self.journal()[0]
        self.assertEqual([i["kind"] for i in leftover["items"]], ["game_mode"])
        self.assertIsNotNone(self.app.undo_entry)
        self.assertEqual(self.app.undo_entry["id"], leftover["id"])
        return leftover

    def test_a_click_that_fails_part_way_keeps_the_failed_item_on_offer(self):
        self.failed_click()
        self.assertEqual(self.app.notes[-1],
                         "RESTORED POWER PLAN   |   COULD NOT RESTORE GAME MODE")
        self.assertEqual(self.app.undo_lbl.text, "UNDO INCOMPLETE - CLICK TO RETRY")

    def test_clicking_again_after_a_failed_click_retries_only_the_leftover_item(self):
        leftover = self.failed_click()
        self.assertEqual(self.app.undo_lbl.text, "UNDO INCOMPLETE - CLICK TO RETRY")

        # the second click rebuilds its undo from that item alone: no plan write, just the
        # Game Mode value that failed
        before = self.app._boost_gen
        with restore_calls() as calls:
            self.app.undo_last_session()
        self.assertEqual(calls, [("game_mode", False)])
        self.assertEqual(self.app._boost_gen, before + 1)   # superseded the first click
        self.assertEqual(self.journal(), [])
        self.assertIsNone(self.app.undo_entry)
        self.assertIsNone(self.app.badges[-1])
        self.assertEqual(self.app.undo_lbl.text, "")
        self.assertEqual(self.app.notes[-1], "RESTORED GAME MODE")
        self.assertEqual(self.app._boost_active, 0)

    def test_clicking_without_an_offer_changes_nothing(self):
        entry_id = sf.journal_add([{"kind": "power_plan", "was": GUID_BALANCED}])
        with restore_calls() as calls:
            self.app.undo_last_session()
        self.assertIsNone(self.app.undo_entry)
        self.assertEqual(calls, [])
        self.assertEqual([e["id"] for e in self.journal()], [entry_id])
        self.assertEqual(self.app.notes, [])
        self.assertEqual(self.app.undo_lbl.text, "")


if __name__ == "__main__":
    unittest.main()
